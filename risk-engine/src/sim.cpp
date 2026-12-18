// Market simulator. Two modes:
//   batch (default): builds a packet stream with injected faults, can record it and replay it.
//   continuous (--continuous 1): runs until stopped, takes control commands on standard input
//   (rate, loss, volatility, price shocks, switching a feed off) and prints its state as JSON lines.
// All data it produces is simulated: a mean-reverting random walk for spot, constant volatility and rate.
#include <poll.h>
#include <csignal>
#include <chrono>
#include <fstream>
#include <sstream>
#include <thread>
#include <vector>
#include "json.hpp"
#include "market.hpp"
#include "net.hpp"
#include "pricer.hpp"
using namespace risk;

static volatile sig_atomic_t g_stop = 0;
static void on_signal(int) { g_stop = 1; }

namespace {

struct Live {
    double rate = 1000, drop = 0, dup = 0, reorder = 0, vol = 0.2, rf = 0.06, tick_move = 0.0002;
    int burst = 1;
    bool paused = false, feed_on[2] = {true, true};
};

std::string reply(const char* cmd, bool ok, const std::string& error = "") {
    Json j;
    j.begin_object().kvs("ack", cmd).kvb("ok", ok);
    if (!ok) j.kvs("error", error);
    j.end_object();
    return j.text();
}

bool number(const std::string& s, double& v) {
    char* end = nullptr;
    v = strtod(s.c_str(), &end);
    return !s.empty() && *end == 0 && std::isfinite(v);
}

// Commands: set key=value ...   pause   resume   reset   feed a|b on|off   jump PERCENT   quit
// reset puts every setting and the spot level back to their start-up values; sequence numbers keep counting.
// Every value is range-checked; a bad command changes nothing.
std::string handle(const std::string& line, Live& live, double& log_spot, bool& quit, const Live& initial, double anchor) {
    std::istringstream in(line);
    std::string cmd;
    in >> cmd;
    if (cmd == "pause") { live.paused = true; return reply("pause", true); }
    if (cmd == "resume") { live.paused = false; return reply("resume", true); }
    if (cmd == "reset") { live = initial; log_spot = anchor; return reply("reset", true); }
    if (cmd == "quit") { quit = true; return reply("quit", true); }
    if (cmd == "feed") {
        std::string which, state;
        in >> which >> state;
        if ((which != "a" && which != "b") || (state != "on" && state != "off")) return reply("feed", false, "usage: feed a|b on|off");
        live.feed_on[which == "b"] = state == "on";
        return reply("feed", true);
    }
    if (cmd == "jump") {
        std::string text;
        double pct = 0;
        in >> text;
        if (!number(text, pct) || pct < -20 || pct > 20) return reply("jump", false, "jump needs a percentage between -20 and 20");
        log_spot += std::log1p(pct / 100);
        return reply("jump", true);
    }
    if (cmd != "set") return reply(cmd.c_str(), false, "unknown command");
    Live next = live;
    std::string token;
    while (in >> token) {
        const size_t eq = token.find('=');
        double v = 0;
        if (eq == std::string::npos || !number(token.substr(eq + 1), v)) return reply("set", false, "bad token '" + token + "'");
        const std::string k = token.substr(0, eq);
        auto range = [&](double lo, double hi) { return v >= lo && v <= hi; };
        if (k == "rate" && range(1, 200000)) next.rate = v;
        else if (k == "drop" && range(0, 1)) next.drop = v;
        else if (k == "dup" && range(0, 1)) next.dup = v;
        else if (k == "reorder" && range(0, 1)) next.reorder = v;
        else if (k == "burst" && range(1, 10000) && v == std::floor(v)) next.burst = static_cast<int>(v);
        else if (k == "vol" && range(0.01, 2)) next.vol = v;
        else if (k == "rf" && range(-0.5, 0.5)) next.rf = v;
        else if (k == "tick_move" && range(0, 0.01)) next.tick_move = v;
        else return reply("set", false, "unknown key or value out of range: " + token);
    }
    live = next;
    return reply("set", true);
}

int run_continuous(int fd, const sockaddr_in to[2], uint64_t seed, double spot0, const Live& initial, bool control_stdin) {
    Live live = initial;
    Normal z(seed);
    std::mt19937_64 faults(seed + 1);
    auto chance = [&](double p) { return (faults() >> 11) * 0x1.0p-53 < p; };
    const double anchor = std::log(spot0), kappa = 0.00001;     // mean reversion keeps spot near its start
    double log_spot = anchor;
    uint64_t seq = 0, sent[2] = {}, dropped[2] = {}, errors = 0;
    Packet held[2] = {};
    bool has_held[2] = {false, false};
    auto send_packet = [&](int f, const Packet& p) {
        if (sendto(fd, &p, sizeof p, 0, reinterpret_cast<const sockaddr*>(&to[f]), sizeof to[f]) == sizeof p) ++sent[f];
        else ++errors;
    };
    std::string pending;
    auto now = [] { return std::chrono::steady_clock::now(); };
    auto next_tick = now(), next_status = now();
    bool quit = false;
    while (!g_stop && !quit) {
        if (control_stdin) {
            pollfd in{0, POLLIN, 0};
            while (poll(&in, 1, 0) > 0) {
                char buf[512];
                const ssize_t n = read(0, buf, sizeof buf);
                if (n <= 0) { quit = true; break; }                         // the controlling program is gone
                pending.append(buf, static_cast<size_t>(n));
                if (pending.size() > 4096) pending.clear();                  // never grow without bound
                for (size_t nl; (nl = pending.find('\n')) != std::string::npos; pending.erase(0, nl + 1)) {
                    puts(handle(pending.substr(0, nl), live, log_spot, quit, initial, anchor).c_str());
                    fflush(stdout);
                }
            }
        }
        if (now() >= next_status) {
            Json j;
            j.begin_object().key("sim").begin_object()
                .kvs("mode", "continuous").kvi("seq", static_cast<long long>(seq)).kv("spot", std::exp(log_spot))
                .kv("vol", live.vol).kv("rf", live.rf).kv("rate", live.rate).kv("drop", live.drop).kv("dup", live.dup)
                .kv("reorder", live.reorder).kvi("burst", live.burst).kv("tick_move", live.tick_move)
                .kvb("paused", live.paused).kvb("feed_a", live.feed_on[0]).kvb("feed_b", live.feed_on[1])
                .key("sent").begin_array().integer(static_cast<long long>(sent[0])).integer(static_cast<long long>(sent[1])).end_array()
                .key("dropped").begin_array().integer(static_cast<long long>(dropped[0])).integer(static_cast<long long>(dropped[1])).end_array()
                .kvi("send_errors", static_cast<long long>(errors))
                .end_object().end_object();
            puts(j.text().c_str());
            fflush(stdout);
            next_status = now() + std::chrono::milliseconds(500);
        }
        if (live.paused) {
            std::this_thread::sleep_for(std::chrono::milliseconds(20));
            next_tick = now();
            continue;
        }
        for (int b = 0; b < live.burst; ++b) {
            log_spot += -kappa * (log_spot - anchor) + live.tick_move * z();
            const Packet p{kMagic, kVersion, ++seq, std::exp(log_spot), live.vol, live.rf};
            for (int f = 0; f < 2; ++f) {                                   // faults hit each feed independently
                if (!live.feed_on[f]) continue;
                if (chance(live.drop)) { ++dropped[f]; continue; }
                if (!has_held[f] && chance(live.reorder)) { held[f] = p; has_held[f] = true; continue; }
                send_packet(f, p);
                if (has_held[f]) { send_packet(f, held[f]); has_held[f] = false; }   // the older one arrives late
                if (chance(live.dup)) send_packet(f, p);
            }
        }
        next_tick += std::chrono::nanoseconds(static_cast<int64_t>(1e9 * live.burst / live.rate));
        if (now() > next_tick + std::chrono::seconds(1)) next_tick = now();          // never try to catch up in a flood
        std::this_thread::sleep_until(next_tick);
    }
    printf("stopped after %llu ticks\n", static_cast<unsigned long long>(seq));
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    check_flags(argc, argv, {"--group", "--group-b", "--iface", "--port", "--count", "--rate", "--drop", "--dup",
                             "--reorder", "--burst", "--seed", "--record", "--replay", "--kill-a-after",
                             "--continuous", "--control-stdin", "--vol", "--rf", "--tick-move", "--spot"});
    const std::string group = ipv4(argc, argv, "--group", "239.1.1.1", true);
    const std::string iface = ipv4(argc, argv, "--iface", "127.0.0.1", false);
    const int port = static_cast<int>(num_in(argc, argv, "--port", 30001, 1, 65534, true));
    const int count = static_cast<int>(num_in(argc, argv, "--count", 10000, 1, 100000000, true));
    const double rate = num_in(argc, argv, "--rate", 1000, 1, 1e7), drop = num_in(argc, argv, "--drop", 0, 0, 1),
                 dup = num_in(argc, argv, "--dup", 0, 0, 1), reorder = num_in(argc, argv, "--reorder", 0, 0, 1);
    const int burst = static_cast<int>(num_in(argc, argv, "--burst", 1, 1, 1000000, true));
    const uint64_t seed = static_cast<uint64_t>(num_in(argc, argv, "--seed", 7, 0, 9e15, true));
    const bool continuous = num_in(argc, argv, "--continuous", 0, 0, 1, true) != 0;
    const bool control_stdin = num_in(argc, argv, "--control-stdin", 0, 0, 1, true) != 0;
    const double vol = num_in(argc, argv, "--vol", 0.2, 0.01, 2), rf = num_in(argc, argv, "--rf", 0.06, -0.5, 0.5),
                 tick_move = num_in(argc, argv, "--tick-move", 0.0002, 0, 0.01), spot0 = num_in(argc, argv, "--spot", 36, 1, 10000);
    const std::string record = arg(argc, argv, "--record", ""), replay = arg(argc, argv, "--replay", "");
    if (continuous && (!record.empty() || !replay.empty() || arg(argc, argv, "--kill-a-after", "") != "")) {
        fprintf(stderr, "--continuous cannot be combined with --record, --replay or --kill-a-after\n");
        return 1;
    }
    if (!continuous && control_stdin) { fprintf(stderr, "--control-stdin needs --continuous 1\n"); return 1; }
    if (continuous && burst > 10000) { fprintf(stderr, "--burst must be at most 10000 in continuous mode\n"); return 1; }
    if (continuous && rate > 200000) { fprintf(stderr, "--rate must be at most 200000 in continuous mode\n"); return 1; }

    // The packet stream, including injected faults, is built first so it can be saved and replayed.
    struct Msg { uint64_t feed; Packet p; };
    std::vector<Msg> stream;
    if (continuous) {
        // nothing to prepare
    } else if (!replay.empty()) {
        std::ifstream in(replay, std::ios::binary);
        if (!in) { fprintf(stderr, "cannot open %s\n", replay.c_str()); return 1; }
        Msg msg;
        while (in.read(reinterpret_cast<char*>(&msg), sizeof msg)) stream.push_back(msg);
        if (in.gcount() != 0 || stream.empty()) { fprintf(stderr, "%s is empty or truncated\n", replay.c_str()); return 1; }
    } else {
        Normal z(seed);
        std::mt19937_64 faults(seed + 1);
        auto chance = [&](double pr) { return (faults() >> 11) * 0x1.0p-53 < pr; };
        double spot = spot0;
        for (int i = 1; i <= count; ++i) {
            spot *= std::exp(tick_move * z());
            const Packet p{kMagic, kVersion, static_cast<uint64_t>(i), spot, vol, rf};
            for (uint64_t feed = 0; feed < 2; ++feed) {   // faults hit each feed independently
                if (chance(drop)) continue;
                stream.push_back({feed, p});
                if (chance(dup)) stream.push_back({feed, p});
                else if (chance(reorder) && stream.size() > 1)
                    std::swap(stream[stream.size() - 1], stream[stream.size() - 2]);
            }
        }
        if (!record.empty()) {
            std::ofstream out(record, std::ios::binary);
            out.write(reinterpret_cast<const char*>(stream.data()), stream.size() * sizeof(Msg));
            out.close();
            if (out.fail()) { fprintf(stderr, "cannot write %s\n", record.c_str()); return 1; }
        }
    }

    const int fd = socket(AF_INET, SOCK_DGRAM, 0);
    must(fd >= 0, "socket");
    in_addr out_if{};
    out_if.s_addr = inet_addr(iface.c_str());
    must(setsockopt(fd, IPPROTO_IP, IP_MULTICAST_IF, &out_if, sizeof out_if) == 0, "multicast interface");
    sockaddr_in to[2] = {};
    const std::string groups[2] = {group, ipv4(argc, argv, "--group-b", "239.1.1.2", true)};
    for (int f = 0; f < 2; ++f) {
        to[f].sin_family = AF_INET;
        to[f].sin_port = htons(port + f);
        to[f].sin_addr.s_addr = inet_addr(groups[f].c_str());
    }
    if (continuous) {
        signal(SIGINT, on_signal);
        signal(SIGTERM, on_signal);
        Live live;
        live.rate = rate; live.drop = drop; live.dup = dup; live.reorder = reorder; live.burst = burst;
        live.vol = vol; live.rf = rf; live.tick_move = tick_move;
        const int code = run_continuous(fd, to, seed, spot0, live, control_stdin);
        close(fd);
        return code;
    }
    auto next = std::chrono::steady_clock::now();
    const auto gap = std::chrono::nanoseconds(static_cast<int64_t>(1e9 * burst / rate));
    uint64_t last_slot = 0;
    const uint64_t kill_a = static_cast<uint64_t>(num_in(argc, argv, "--kill-a-after", 0, 0, 1e9, true));   // failover test
    for (const Msg& msg : stream) {      // pace by sequence number, so both feeds go together
        if (kill_a && msg.feed == 0 && msg.p.seq > kill_a) continue;
        const uint64_t slot = (msg.p.seq - 1) / burst;
        if (slot > last_slot) {
            next += gap * (slot - last_slot);
            last_slot = slot;
            std::this_thread::sleep_until(next);
        }
        must(sendto(fd, &msg.p, sizeof(Packet), 0, reinterpret_cast<const sockaddr*>(&to[msg.feed & 1]),
                    sizeof(sockaddr_in)) == sizeof(Packet), "sendto");
    }
    printf("sent %zu packets\n", stream.size());
    close(fd);
}
