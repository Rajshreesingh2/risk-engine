// Phase 3: wire format (full snapshots) and sequence checking.
#pragma once
#include <chrono>
#include <cmath>
#include <cstdint>

namespace risk {

struct Packet {                     // host byte order: sender and receiver must match
    uint32_t magic, version;
    uint64_t seq;
    double spot, vol, rate;
};
static_assert(sizeof(Packet) == 40);
constexpr uint32_t kMagic = 0x4B534952, kVersion = 1;

inline bool valid(const Packet& p, size_t bytes) {
    return bytes == sizeof(Packet) && p.magic == kMagic && p.version == kVersion && p.seq > 0 &&
           std::isfinite(p.spot) && p.spot > 0 && std::isfinite(p.vol) && p.vol > 0 && p.vol < 5 &&
           std::isfinite(p.rate) && std::fabs(p.rate) < 1;
}

struct Sequencer {
    uint64_t last = 0, gaps = 0, old = 0;
    bool accept(uint64_t seq) {
        if (seq <= last) { ++old; return false; }          // duplicate or out of order
        if (last) gaps += seq - last - 1;
        last = seq;
        return true;
    }
};

// Health of one redundant feed, tracked independently of which copy was used.
struct Feed {
    Sequencer seq;
    uint64_t packets = 0, first = 0;
    int64_t last_ns = 0, first_ns = 0;
    bool silent(int64_t now, int64_t limit_ns) const { return !last_ns || now - last_ns > limit_ns; }
};

// Two redundant feeds of identical, globally numbered snapshots: the first copy wins.
struct Arbiter {
    Feed feed[2];
    Sequencer seq;                                   // across both feeds
    bool on_packet(int f, uint64_t s, int64_t now) {  // true if this copy is the one to use
        Feed& x = feed[f];
        ++x.packets;
        x.last_ns = now;
        if (!x.first_ns) x.first_ns = now;
        x.seq.accept(s);                              // this feed's own gaps and duplicates
        if (!seq.accept(s)) return false;
        ++x.first;
        return true;
    }
    // Feed f is "down" when the other feed is alive and f has been silent for longer than limit.
    // A feed that never spoke counts once the other has been alive that long.
    bool feed_down(int f, int64_t now, int64_t limit) const {
        const Feed& other = feed[1 - f];
        if (other.silent(now, limit)) return false;   // nothing to fail over to
        return feed[f].last_ns ? feed[f].silent(now, limit) : now - other.first_ns > limit;
    }
    bool both_silent(int64_t now, int64_t limit) const {
        return (feed[0].last_ns || feed[1].last_ns) && feed[0].silent(now, limit) && feed[1].silent(now, limit);
    }
};

inline int64_t now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               std::chrono::steady_clock::now().time_since_epoch()).count();
}

}  // namespace risk
