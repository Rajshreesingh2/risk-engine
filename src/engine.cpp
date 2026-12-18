// Phases 3-5: receiver thread -> fast risk thread, with a background repricer.
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <sys/mman.h>
#include <atomic>
#include <condition_variable>
#include <csignal>
#include <mutex>
#include <thread>
#include <vector>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/un.h>
#include <unistd.h>
#include <algorithm>
#include <cstring>
#include <string>
#include "book.hpp"
#include "json.hpp"
#include "market.hpp"
#include "net.hpp"
#include "shm.hpp"
#include "spsc.hpp"
using namespace risk;

static std::atomic<bool> stop{false};
static std::atomic<bool> reprice_req{false};            // set by SIGUSR1: "price the newest market now"
static void on_signal(int) { stop = true; }
static void on_reprice(int) { reprice_req.store(true, std::memory_order_relaxed); }

static int64_t wall_ns() {                              // kernel timestamps use CLOCK_REALTIME
    timespec t{};
    clock_gettime(CLOCK_REALTIME, &t);
    return t.tv_sec * 1'000'000'000LL + t.tv_nsec;
}

static void pin(int cpu) {
    if (cpu < 0) return;
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    if (pthread_setaffinity_np(pthread_self(), sizeof set, &set) != 0)
        fprintf(stderr, "warning: could not pin to cpu %d\n", cpu);
}

struct Samples {                                      // preallocated, one writer thread each
    std::vector<int64_t> v;
    explicit Samples(size_t cap) { v.reserve(cap); }
    void add(int64_t x) { if (v.size() < v.capacity()) v.push_back(x); }
    void report(const char* name) {
        if (v.empty()) { printf("%-28s no samples\n", name); return; }
        std::sort(v.begin(), v.end());
        auto at = [&](double q) { return v[static_cast<size_t>(q * (v.size() - 1))] / 1e3; };
        printf("%-28s n=%-8zu p50=%.1f p99=%.1f p99.9=%.1f max=%.1f (us)\n",
               name, v.size(), at(0.5), at(0.99), at(0.999), v.back() / 1e3);
    }
};

// Lock-free latency histogram: 8 sub-buckets per power of two (worst-case 12.5% bucket width), one writer thread,
// any number of readers. Cumulative; the backend differences two snapshots to get a window.
struct Hist {
    static constexpr int kBuckets = 8 * 41;                   // up to about 2^43 ns (2.4 hours)
    std::atomic<uint64_t> n[kBuckets];
    std::atomic<uint64_t> count{0}, sum{0}, max{0};
    Hist() { for (auto& x : n) x.store(0, std::memory_order_relaxed); }
    static int index(int64_t v) {
        if (v < 8) return v < 0 ? 0 : static_cast<int>(v);
        const int o = 63 - __builtin_clzll(static_cast<uint64_t>(v));
        return std::min(kBuckets - 1, (o - 2) * 8 + static_cast<int>((v >> (o - 3)) & 7));
    }
    static int64_t lower(int i) {
        if (i < 8) return i;
        const int o = i / 8 + 2;
        return static_cast<int64_t>(8 + i % 8) << (o - 3);
    }
    void add(int64_t v) {
        if (v < 0) v = 0;
        n[index(v)].fetch_add(1, std::memory_order_relaxed);
        count.fetch_add(1, std::memory_order_relaxed);
        sum.fetch_add(static_cast<uint64_t>(v), std::memory_order_relaxed);
        uint64_t m = max.load(std::memory_order_relaxed);
        while (static_cast<uint64_t>(v) > m && !max.compare_exchange_weak(m, static_cast<uint64_t>(v), std::memory_order_relaxed)) {}
    }
};

struct Lat {                                          // exact samples for the final report, histogram for live telemetry
    Samples s;
    Hist h;
    explicit Lat(size_t cap) : s(cap) {}
    void add(int64_t x) { s.add(x); h.add(x); }
    void report(const char* name) { s.report(name); }
};

// Per-feed counters published by the receiver thread for the telemetry thread (the Arbiter itself is not shared).
struct FeedStat {
    std::atomic<uint64_t> packets{0}, won{0}, gaps{0}, old{0}, last_seq{0};
    std::atomic<int64_t> last_ns{0};
    std::atomic<bool> down{false};
};

static int this_tid() { return static_cast<int>(syscall(SYS_gettid)); }

static bool cpu_ticks(const char* path, uint64_t& out) {          // utime + stime of a task or process
    FILE* f = fopen(path, "r");
    if (!f) return false;
    char buf[1024];
    const size_t n = fread(buf, 1, sizeof buf - 1, f);
    fclose(f);
    buf[n] = 0;
    const char* p = strrchr(buf, ')');
    unsigned long u = 0, s = 0;
    if (!p || sscanf(p + 2, "%*c %*d %*d %*d %*d %*d %*u %*u %*u %*u %*u %lu %lu", &u, &s) != 2) return false;
    out = u + s;
    return true;
}

static double proc_kb(const char* path, const char* key) {        // "Key:   1234 kB" -> 1234
    FILE* f = fopen(path, "r");
    if (!f) return -1;
    char line[256];
    double v = -1;
    const size_t len = strlen(key);
    while (fgets(line, sizeof line, f))
        if (strncmp(line, key, len) == 0 && line[len] == ':') { v = atof(line + len + 1); break; }
    fclose(f);
    return v;
}

static const char* reason_text(int r) {
    switch (r) {
        case 0: return "ok";
        case 1: return "no full repricing yet";
        case 2: return "vol or rate changed since the last repricing";
        case 3: return "spot moved beyond the stale-risk limit";
        case 4: return "last repricing is too old";
        case 5: return "a market update was dropped";
    }
    return "unknown";
}

static int join_feed(const std::string& group, const std::string& iface, int port, int rcvbuf) {
    const int fd = socket(AF_INET, SOCK_DGRAM, 0);
    must(fd >= 0, "socket");
    const int one = 1;
    must(setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one) == 0, "SO_REUSEADDR");
    must(setsockopt(fd, SOL_SOCKET, SO_TIMESTAMPNS, &one, sizeof one) == 0, "SO_TIMESTAMPNS");
    must(setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &rcvbuf, sizeof rcvbuf) == 0, "SO_RCVBUF");
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    addr.sin_addr.s_addr = inet_addr(group.c_str());
    must(bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof addr) == 0, "bind");
    ip_mreq mreq{};
    mreq.imr_multiaddr.s_addr = inet_addr(group.c_str());
    mreq.imr_interface.s_addr = inet_addr(iface.c_str());
    must(setsockopt(fd, IPPROTO_IP, IP_ADD_MEMBERSHIP, &mreq, sizeof mreq) == 0, "join group");
    return fd;
}

// "36:1,40:2" means one put at strike 36 and two at strike 40.
static std::vector<Position> parse_book(const std::string& text) {
    std::vector<Position> out;
    for (size_t at = 0; at < text.size();) {
        size_t end = text.find(',', at);
        if (end == std::string::npos) end = text.size();
        Position p{0, 1};
        const std::string item = text.substr(at, end - at);
        const size_t colon = item.find(':');
        if (!parse_double(item.substr(0, colon), p.strike) || p.strike <= 0 ||
            (colon != std::string::npos && !parse_double(item.substr(colon + 1), p.quantity))) {
            fprintf(stderr, "bad --book entry '%s'\n", item.c_str());
            exit(1);
        }
        out.push_back(p);
        at = end + 1;
    }
    return out;
}

int main(int argc, char** argv) {
    check_flags(argc, argv, {"--group", "--group-b", "--iface", "--port", "--seconds", "--rx-cpu", "--fast-cpu",
                             "--busy", "--stall-ms", "--max-move", "--max-age-ms", "--paths", "--threads",
                             "--mlock", "--rcvbuf", "--book", "--batch", "--buckets", "--memory-mb",
                             "--telemetry-socket", "--telemetry-ms", "--shm-name"});
    const std::string shm_name = arg(argc, argv, "--shm-name", "/risk_engine");
    must(valid_shm_name(shm_name), "--shm-name must look like /name (letters, digits, _ . - only, at most 200 characters)");
    const std::string group = ipv4(argc, argv, "--group", "239.1.1.1", true);
    const std::string iface = ipv4(argc, argv, "--iface", "127.0.0.1", false);
    const int port = static_cast<int>(num_in(argc, argv, "--port", 30001, 1, 65534, true));
    const double seconds = num_in(argc, argv, "--seconds", 10, 0.1, 604800);
    const int rx_cpu = static_cast<int>(num_in(argc, argv, "--rx-cpu", -1, -1, 1023, true));
    const int fast_cpu = static_cast<int>(num_in(argc, argv, "--fast-cpu", -1, -1, 1023, true));
    const bool busy = num_in(argc, argv, "--busy", 0, 0, 1, true) != 0;
    const int stall_ms = static_cast<int>(num_in(argc, argv, "--stall-ms", 0, 0, 60000, true));    // fault injection
    Limits lim;
    lim.max_move = num_in(argc, argv, "--max-move", 0.005, 1e-6, 0.5);
    lim.max_age_ns = static_cast<int64_t>(num_in(argc, argv, "--max-age-ms", 2000, 1, 3.6e6) * 1e6);
    McConfig cfg;
    cfg.train_paths = cfg.price_paths = static_cast<int>(num_in(argc, argv, "--paths", 20000, 1000, 10000000, true));
    cfg.threads = static_cast<int>(num_in(argc, argv, "--threads", 1, 1, 256, true));
    cfg.buckets = static_cast<int>(num_in(argc, argv, "--buckets", cfg.buckets, 1, 100, true));
    cfg.memory_budget = static_cast<size_t>(num_in(argc, argv, "--memory-mb", 2048, 16, 1048576, true)) * kMiB;

    if (num_in(argc, argv, "--mlock", 0, 0, 1, true) != 0 && mlockall(MCL_CURRENT | MCL_FUTURE) != 0) perror("mlockall");
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    signal(SIGUSR1, on_reprice);

    const int rcvbuf = static_cast<int>(num_in(argc, argv, "--rcvbuf", 4 << 20, 4096, 1073741824, true));
    const std::string group_b = ipv4(argc, argv, "--group-b", "239.1.1.2", true);
    const pollfd feeds_init[2] = {{join_feed(group, iface, port, rcvbuf), POLLIN, 0},
                                  {join_feed(group_b, iface, port + 1, rcvbuf), POLLIN, 0}};
    const std::vector<Position> positions = parse_book(arg(argc, argv, "--book", "40:1"));
    must(!positions.empty(), "empty --book");
    const MemoryPlan plan = plan_memory(Contract{}, cfg, positions.size());
    if (plan.total > cfg.memory_budget) {                 // refuse before touching shared memory or the network
        fprintf(stderr, "memory budget: this configuration needs about %.0f MiB but the budget is %.0f MiB; "
                        "lower --paths, --threads or --book, or raise --memory-mb\n",
                plan.total / double(kMiB), cfg.memory_budget / double(kMiB));
        return 1;
    }
    printf("memory plan: about %.0f MiB of a %.0f MiB budget\n", plan.total / double(kMiB), cfg.memory_budget / double(kMiB));
    fflush(stdout);
    SeqSlot* slot = open_writer(shm_name.c_str());
    if (!slot) { fprintf(stderr, "cannot open shared memory: is another engine running?\n"); return 1; }
    slot->write(RiskState{{}, {}, {}, {}, {}, now_ns(), false});     // replace any previous run's risk
    const int batch = static_cast<int>(num_in(argc, argv, "--batch", 32, 1, 64, true));
    if (batch < 1 || batch > 64) { fprintf(stderr, "--batch must be 1 to 64\n"); return 1; }
    Arbiter arb;
    Lat kernel(2'000'000);

    static SpscQueue<Tick, 1024> queue;
    std::mutex latest_m, result_m;
    std::condition_variable latest_cv;
    Tick latest, newest;                      // newest is kept after the repricer takes it, for a manual repricing
    Full result;
    bool has_latest = false, has_result = false, has_newest = false;
    std::atomic<uint64_t> dropped_seq{0};
    std::atomic<uint64_t> drops{0}, skipped{0}, malformed{0}, repriced{0}, published{0}, unreliable{0};
    Lat rx(2'000'000), fast(2'000'000), full(100'000), pub(100'000);   // pub: repricing done -> visible to the fast path
    FeedStat fstat[2];
    std::atomic<uint64_t> g_gaps{0}, g_old{0}, g_last_seq{0};
    std::atomic<bool> g_dead{false};
    std::atomic<double> g_spot{0}, g_vol{0}, g_rate{0};
    std::atomic<int64_t> g_market_ns{0};
    std::atomic<uint64_t> reprice_errors{0}, manual_reprices{0}, queue_high{0};
    std::atomic<int64_t> repricing_since{0};                 // nonzero while a full repricing is running
    std::atomic<int64_t> beat[4] = {};                       // receiver, repricer, fast path, telemetry
    std::atomic<int> tids[4] = {};
    std::mutex detail_m;                                     // per-position Greeks of the newest repricing
    std::vector<Greeks> detail;
    Tick detail_base;
    double detail_ms = 0, detail_done_wall_ms = 0;
    std::string last_error;
    const std::string telemetry_path = arg(argc, argv, "--telemetry-socket", "");
    const int telemetry_ms = static_cast<int>(num_in(argc, argv, "--telemetry-ms", 250, 50, 5000, true));
    must(telemetry_path.size() < sizeof(sockaddr_un::sun_path), "--telemetry-socket path too long");
    for (auto& b : beat) b = now_ns();

    std::thread receiver([&] {                        // never blocks on pricing
        pin(rx_cpu);
        tids[0] = this_tid();
        bool reported[2] = {};
        bool both_reported = false;
        pollfd feeds[2] = {feeds_init[0], feeds_init[1]};
        static char data[64][256];
        static char control[64][64];
        mmsghdr msgs[64];
        iovec iov[64];
        while (!stop) {
            beat[0] = now_ns();
            const int ready = poll(feeds, 2, 50);     // a timeout still falls through to the health check
            for (int f = 0; f < 2 && ready > 0; ++f) {  // at most one batch per feed, then the other
                if (!(feeds[f].revents & POLLIN)) continue;
                for (int i = 0; i < batch; ++i) {
                    iov[i] = {data[i], sizeof data[i]};
                    msgs[i] = {};
                    msgs[i].msg_hdr.msg_iov = &iov[i];
                    msgs[i].msg_hdr.msg_iovlen = 1;
                    msgs[i].msg_hdr.msg_control = control[i];
                    msgs[i].msg_hdr.msg_controllen = sizeof control[i];
                }
                const int got = recvmmsg(feeds[f].fd, msgs, batch, MSG_DONTWAIT, nullptr);
                for (int i = 0; i < got; ++i) {
                    const int64_t t0 = now_ns(), wall = wall_ns();
                    for (cmsghdr* h = CMSG_FIRSTHDR(&msgs[i].msg_hdr); h; h = CMSG_NXTHDR(&msgs[i].msg_hdr, h))
                        if (h->cmsg_level == SOL_SOCKET && h->cmsg_type == SCM_TIMESTAMPNS) {
                            timespec ts;
                            memcpy(&ts, CMSG_DATA(h), sizeof ts);
                            kernel.add(wall - (ts.tv_sec * 1'000'000'000LL + ts.tv_nsec));
                        }
                    Packet p{};
                    const size_t n = msgs[i].msg_len;
                    memcpy(&p, data[i], std::min(n, sizeof p));
                    if (!valid(p, n)) { ++malformed; continue; }
                    if (!arb.on_packet(f, p.seq, t0)) continue;
                    const Tick t{p.seq, {p.spot, p.vol, p.rate}, t0};
                    g_spot = p.spot; g_vol = p.vol; g_rate = p.rate; g_last_seq = p.seq; g_market_ns = t0;
                    if (!queue.push(t)) { ++drops; dropped_seq.store(p.seq, std::memory_order_release); }
                    {
                        std::lock_guard<std::mutex> l(latest_m);
                        if (has_latest) ++skipped;    // repricer never saw the previous one
                        latest = newest = t;
                        has_latest = has_newest = true;
                    }
                    latest_cv.notify_one();
                    rx.add(now_ns() - t0);
                }
            }
            const int64_t now = now_ns();             // say when one feed dies or recovers
            for (int f = 0; f < 2; ++f) {
                if (!reported[f] && arb.feed_down(f, now, 500'000'000)) {
                    fprintf(stderr, "feed %c SILENT, running on the other\n", 'A' + f);
                    reported[f] = true;
                } else if (reported[f] && !arb.feed[f].silent(now, 500'000'000)) {   // only real packets clear it
                    fprintf(stderr, "feed %c back\n", 'A' + f);
                    reported[f] = false;
                }
            }
            const bool dead = arb.both_silent(now, 500'000'000);
            if (dead != both_reported) {
                fprintf(stderr, "%s\n", dead ? "BOTH feeds silent: risk will go unreliable" : "market data is back");
                both_reported = dead;
            }
            g_dead = dead;
            g_gaps = arb.seq.gaps;
            g_old = arb.seq.old;
            for (int f = 0; f < 2; ++f) {                // publish for the telemetry thread
                fstat[f].packets = arb.feed[f].packets;
                fstat[f].won = arb.feed[f].first;
                fstat[f].gaps = arb.feed[f].seq.gaps;
                fstat[f].old = arb.feed[f].seq.old;
                fstat[f].last_seq = arb.feed[f].seq.last;
                fstat[f].last_ns = arb.feed[f].last_ns;
                fstat[f].down = arb.feed_down(f, now, 500'000'000);
            }
        }
    });

    std::thread repricer([&] {
        const Contract c;
        tids[1] = this_tid();
        while (!stop) {
            beat[1] = now_ns();
            Tick t;
            {
                std::unique_lock<std::mutex> l(latest_m);
                latest_cv.wait_for(l, std::chrono::milliseconds(50), [&] { return has_latest || reprice_req.load(std::memory_order_relaxed); });
                const bool wanted = reprice_req.load(std::memory_order_relaxed);
                if (!has_latest && !(wanted && has_newest)) {
                    if (wanted) reprice_req = false;                // nothing has ever arrived, so there is nothing to price
                    continue;
                }
                t = has_latest ? latest : newest;
                has_latest = false;
            }
            if (reprice_req.exchange(false)) ++manual_reprices;
            const int64_t a = now_ns();
            repricing_since = a;
            Greeks g;
            std::vector<Greeks> per;
            try {
                if (stall_ms) std::this_thread::sleep_for(std::chrono::milliseconds(stall_ms));
                g = mc_book(c, t.mkt, cfg, positions, &per);
            } catch (const std::exception& e) {        // keep serving the fast path; risk goes unreliable as it ages
                repricing_since = 0;
                ++reprice_errors;
                {
                    std::lock_guard<std::mutex> l(detail_m);
                    last_error = e.what();
                }
                fprintf(stderr, "repricing failed: %s\n", e.what());
                std::this_thread::sleep_for(std::chrono::milliseconds(500));
                continue;
            }
            repricing_since = 0;
            const int64_t b = now_ns();
            {
                std::lock_guard<std::mutex> l(detail_m);
                detail = per;
                detail_base = t;
                detail_ms = (b - a) / 1e6;
                detail_done_wall_ms = wall_ns() / 1e6;
                last_error.clear();
            }
            {
                std::lock_guard<std::mutex> l(result_m);
                result = {t, g, b};
                has_result = true;
            }
            full.add(b - a);
            ++repriced;
        }
    });

    std::thread fast_path([&] {                       // the only publisher of risk
        pin(fast_cpu);
        tids[2] = this_tid();
        Book book(lim);
        RiskState shown;
        int64_t next_beat = 0;
        const int64_t start = now_ns();
        int64_t next_print = start + 1'000'000'000;
        while (!stop) {
            beat[2] = now_ns();
            bool worked = false;
            if (result_m.try_lock()) {
                if (has_result) { pub.add(now_ns() - result.done_ns); book.on_full(result); has_result = false; worked = true; }
                result_m.unlock();
            }
            book.on_drop(dropped_seq.load(std::memory_order_acquire));
            Tick t;
            if (const uint64_t d = queue.depth(); d > queue_high.load(std::memory_order_relaxed)) queue_high.store(d, std::memory_order_relaxed);
            while (queue.pop(t)) {
                book.on_tick(t);
                shown = book.state(now_ns());
                fast.add(shown.calc_ns ? shown.calc_ns - t.recv_ns : now_ns() - t.recv_ns);
                slot->write(shown);
                ++published;
                if (!shown.reliable) ++unreliable;
                worked = true;
            }
            const int64_t now = now_ns();
            shown = book.state(now);                  // age can expire with no new data
            if (now >= next_beat) {                   // heartbeat for the monitor
                slot->write(shown);
                next_beat = now + 10'000'000;
            }
            if (now >= next_print) {
                printf("t=%2llds market=%llu priced=%llu price=%.4f delta=%.4f %s\n",
                       (long long)((now - start) / 1'000'000'000), (unsigned long long)shown.market_version,
                       (unsigned long long)shown.pricing_version, shown.price, shown.delta,
                       shown.reliable ? "OK" : "UNRELIABLE");
                fflush(stdout);
                next_print += 1'000'000'000;
            }
            if (!worked && !busy) std::this_thread::sleep_for(std::chrono::microseconds(20));
        }
    });

    std::thread telemetry([&] {                       // reads shared state and sends one JSON line per interval
        if (telemetry_path.empty()) return;
        tids[3] = this_tid();
        const long hz = sysconf(_SC_CLK_TCK);
        const int64_t start = now_ns();
        uint64_t prev_ticks[5] = {};
        int64_t prev_ns = start;
        int sock = -1;
        auto connect_socket = [&] {
            sock = socket(AF_UNIX, SOCK_STREAM, 0);
            if (sock < 0) return;
            timeval tv{0, 200'000};
            setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
            sockaddr_un a{};
            a.sun_family = AF_UNIX;
            strncpy(a.sun_path, telemetry_path.c_str(), sizeof a.sun_path - 1);
            if (connect(sock, reinterpret_cast<sockaddr*>(&a), sizeof a) != 0) { close(sock); sock = -1; }
        };
        static const char* names[4] = {"receiver", "repricer", "fast path", "telemetry"};
        while (!stop) {
            beat[3] = now_ns();
            const int64_t now = now_ns();
            auto ago_ms = [&](int64_t then) { return std::max<int64_t>(0, now - then) / 1e6; };   // clocks race by nanoseconds
            const double dt = std::max(1e-3, (now - prev_ns) / 1e9);
            prev_ns = now;
            Json j;
            j.begin_object().key("engine").begin_object();
            j.kvi("pid", getpid()).kv("wall_ms", wall_ns() / 1e6).kv("uptime_s", (now - start) / 1e9);
            j.key("config").begin_object().kvi("paths", cfg.price_paths).kvi("buckets", cfg.buckets)
                .kvi("threads", cfg.threads).kv("memory_budget_mb", cfg.memory_budget / double(kMiB))
                .kv("memory_estimate_mb", plan.total / double(kMiB)).kv("max_move", lim.max_move)
                .kv("max_age_ms", lim.max_age_ns / 1e6).kvi("stall_ms", stall_ms).kvs("group_a", group)
                .kvs("group_b", group_b).kvi("port", port).kvs("book_text", arg(argc, argv, "--book", "40:1"));
            j.key("book").begin_array();
            for (const auto& p : positions) j.begin_object().kv("strike", p.strike).kv("quantity", p.quantity).end_object();
            j.end_array().end_object();

            const double spot = g_spot, vol = g_vol, rate = g_rate;
            j.key("market").begin_object().kvi("seq", static_cast<long long>(g_last_seq.load())).kv("spot", spot)
                .kv("vol", vol).kv("rate", rate);
            j.key("age_ms");
            if (g_market_ns.load()) j.num(ago_ms(g_market_ns.load())); else j.null();
            j.end_object();

            RiskState r;
            const bool have_risk = slot->read(r) && r.market_version > 0;
            std::vector<Greeks> pos;
            Tick base;
            double full_ms, done_wall_ms;
            {
                std::lock_guard<std::mutex> l(detail_m);
                pos = detail;
                base = detail_base;
                full_ms = detail_ms;
                done_wall_ms = detail_done_wall_ms;
            }
            j.key("risk");
            if (!have_risk) j.null();
            else {
                j.begin_object().kv("price", r.price).kv("delta", r.delta).kv("gamma", r.gamma)
                    .kvi("market_version", static_cast<long long>(r.market_version))
                    .kvi("pricing_version", static_cast<long long>(r.pricing_version))
                    .kvb("reliable", r.reliable).kvi("reason", r.reason).kvs("reason_text", reason_text(r.reason))
                    .kv("published_age_ms", ago_ms(r.calc_ns))
                    .kv("version_lag", static_cast<double>(r.market_version - r.pricing_version));
                j.key("base_age_ms");
                if (base.recv_ns) j.num(ago_ms(base.recv_ns)); else j.null();
                j.kv("move_pct", base.mkt.spot > 0 ? (spot - base.mkt.spot) / base.mkt.spot * 100 : 0).end_object();
            }
            j.key("pricing").begin_object().kv("last_full_ms", full_ms).kv("last_done_wall_ms", done_wall_ms)
                .kvi("manual_requests", static_cast<long long>(manual_reprices.load())).kvi("base_seq", static_cast<long long>(base.seq))
                .kv("base_spot", base.mkt.spot).kv("base_vol", base.mkt.vol).kv("base_rate", base.mkt.rate);
            const int64_t since = repricing_since.load();
            j.kvb("running", since != 0).kv("running_ms", since ? ago_ms(since) : 0.0);
            j.key("positions").begin_array();
            for (size_t i = 0; i < pos.size() && i < positions.size(); ++i)
                j.begin_object().kv("strike", positions[i].strike).kv("quantity", positions[i].quantity)
                    .kv("price", pos[i].price).kv("delta", pos[i].delta).kv("gamma", pos[i].gamma)
                    .kv("stderr", pos[i].stderr_).end_object();
            j.end_array().end_object();

            j.key("feeds").begin_object();
            for (int f = 0; f < 2; ++f) {
                const FeedStat& s = fstat[f];
                j.key(f ? "b" : "a").begin_object().kvi("packets", static_cast<long long>(s.packets.load()))
                    .kvi("won", static_cast<long long>(s.won.load())).kvi("gaps", static_cast<long long>(s.gaps.load()))
                    .kvi("old_or_dup", static_cast<long long>(s.old.load()))
                    .kvi("last_seq", static_cast<long long>(s.last_seq.load())).kvb("down", s.down.load());
                j.key("age_ms");
                if (s.last_ns.load()) j.num(ago_ms(s.last_ns.load())); else j.null();
                j.end_object();
            }
            j.kvi("gaps", static_cast<long long>(g_gaps.load())).kvi("old_or_dup", static_cast<long long>(g_old.load()))
                .kvi("malformed", static_cast<long long>(malformed.load())).kvi("queue_drops", static_cast<long long>(drops.load()))
                .kvi("skipped", static_cast<long long>(skipped.load())).kvb("both_silent", g_dead.load()).end_object();
            j.key("queue").begin_object().kvi("capacity", static_cast<long long>(queue.capacity()))
                .kvi("depth", static_cast<long long>(queue.depth())).kvi("high_water", static_cast<long long>(queue_high.load())).end_object();
            j.key("counters").begin_object().kvi("repriced", static_cast<long long>(repriced.load()))
                .kvi("published", static_cast<long long>(published.load()))
                .kvi("unreliable", static_cast<long long>(unreliable.load()))
                .kvi("reprice_errors", static_cast<long long>(reprice_errors.load())).end_object();
            {
                std::lock_guard<std::mutex> l(detail_m);
                j.key("last_error");
                if (last_error.empty()) j.null(); else j.str(last_error);
            }

            j.key("hist").begin_object();
            auto hist = [&](const char* name, const Hist& h) {
                j.key(name).begin_object().kvi("count", static_cast<long long>(h.count.load()))
                    .kv("sum_ns", static_cast<double>(h.sum.load())).kv("max_ns", static_cast<double>(h.max.load()));
                j.key("b").begin_array();
                for (int i = 0; i < Hist::kBuckets; ++i) {
                    const uint64_t c = h.n[i].load(std::memory_order_relaxed);
                    if (c) j.begin_array().num(static_cast<double>(Hist::lower(i))).integer(static_cast<long long>(c)).end_array();
                }
                j.end_array().end_object();
            };
            hist("kernel", kernel.h); hist("rx", rx.h); hist("fast", fast.h); hist("full", full.h); hist("publish", pub.h);
            j.end_object();

            j.key("threads").begin_array();
            for (int t = 0; t < 4; ++t) {
                uint64_t ticks = 0;
                char path[64];
                snprintf(path, sizeof path, "/proc/self/task/%d/stat", tids[t].load());
                const bool ok = tids[t].load() && cpu_ticks(path, ticks);
                const double cpu = ok ? 100.0 * (ticks - prev_ticks[t]) / hz / dt : 0;
                if (ok) prev_ticks[t] = ticks;
                const int64_t age = std::max<int64_t>(0, now - beat[t].load());
                const bool busy_repricing = t == 1 && since != 0;
                const char* status = busy_repricing ? "repricing" : age > 1'000'000'000 ? "stalled" : "running";
                j.begin_object().kvs("name", names[t]).kvi("tid", tids[t].load()).kv("cpu_pct", cpu).kvs("status", status)
                    .kv("heartbeat_age_ms", age / 1e6).end_object();
            }
            j.end_array();
            uint64_t pt = 0;
            const bool pok = cpu_ticks("/proc/self/stat", pt);
            const double pcpu = pok ? 100.0 * (pt - prev_ticks[4]) / hz / dt : 0;
            if (pok) prev_ticks[4] = pt;
            j.key("process").begin_object().kv("cpu_pct", pcpu).kv("rss_mb", proc_kb("/proc/self/status", "VmRSS") / 1024)
                .kv("peak_rss_mb", proc_kb("/proc/self/status", "VmHWM") / 1024)
                .kv("os_threads", proc_kb("/proc/self/status", "Threads")).end_object();
            double load1 = 0;
            if (FILE* lf = fopen("/proc/loadavg", "r")) { if (fscanf(lf, "%lf", &load1) != 1) load1 = 0; fclose(lf); }
            j.key("host").begin_object().kvi("cpus", sysconf(_SC_NPROCESSORS_ONLN)).kv("load1", load1)
                .kv("mem_total_mb", proc_kb("/proc/meminfo", "MemTotal") / 1024)
                .kv("mem_available_mb", proc_kb("/proc/meminfo", "MemAvailable") / 1024).end_object();
            j.end_object().end_object();

            std::string line = j.text();
            line += '\n';
            if (sock < 0) connect_socket();
            if (sock >= 0 && send(sock, line.data(), line.size(), MSG_NOSIGNAL) != static_cast<ssize_t>(line.size())) {
                close(sock);                          // backend gone or too slow: drop this line, reconnect next time
                sock = -1;
            }
            for (int waited = 0; waited < telemetry_ms && !stop; waited += 10) std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
        if (sock >= 0) close(sock);
    });

    const int64_t end = now_ns() + static_cast<int64_t>(seconds * 1e9);
    while (!stop && now_ns() < end) std::this_thread::sleep_for(std::chrono::milliseconds(20));
    stop = true;
    receiver.join();
    repricer.join();
    fast_path.join();
    telemetry.join();
    for (const auto& f : feeds_init) close(f.fd);

    printf("\n");
    kernel.report("kernel rx -> user space");
    rx.report("user rx -> market state");
    fast.report("user rx -> fast risk");
    full.report("full repricing");
    pub.report("repricing -> published");
    for (int f = 0; f < 2; ++f)
        printf("feed %c: packets=%llu first=%llu gaps=%llu old_or_dup=%llu\n", 'A' + f,
               (unsigned long long)arb.feed[f].packets, (unsigned long long)arb.feed[f].first,
               (unsigned long long)arb.feed[f].seq.gaps, (unsigned long long)arb.feed[f].seq.old);
    printf("gaps=%llu old_or_dup=%llu malformed=%llu queue_drops=%llu\n", (unsigned long long)arb.seq.gaps,
           (unsigned long long)arb.seq.old, (unsigned long long)malformed, (unsigned long long)drops);
    printf("repriced=%llu skipped=%llu published=%llu unreliable=%.2f%%\n", (unsigned long long)repriced,
           (unsigned long long)skipped, (unsigned long long)published,
           published ? 100.0 * unreliable / published : 0.0);
}
