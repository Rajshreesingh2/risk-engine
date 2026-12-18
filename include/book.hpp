// Phase 4: decides what risk to publish. No threads or sockets, so it is easy to test.
#pragma once
#include <cstdint>
#include <type_traits>
#include "pricer.hpp"

namespace risk {

struct Tick   { uint64_t seq = 0; Market mkt; int64_t recv_ns = 0; };
struct Full   { Tick base; Greeks g; int64_t done_ns = 0; };
struct Limits { double max_move = 0.005; int64_t max_age_ns = 2'000'000'000; };

struct RiskState {
    double price = 0, delta = 0, gamma = 0;
    uint64_t market_version = 0, pricing_version = 0;
    int64_t calc_ns = 0;
    bool reliable = false;
    uint8_t reason = 0;              // 0 ok; see reason_text() in the engine
    char pad_[6] = {};               // explicit, so no indeterminate padding is published
};
static_assert(sizeof(RiskState) == 56 && std::is_trivially_copyable<RiskState>::value);

class Book {
    Limits lim_;
    Tick latest_;
    Full base_;
    uint64_t dropped_seq_ = 0;       // newest update lost to a full queue
public:
    explicit Book(Limits l) : lim_(l) {}
    void on_tick(const Tick& t) { if (t.seq > latest_.seq) latest_ = t; }
    bool on_full(const Full& f) {    // late or out-of-order results are rejected
        if (f.base.seq <= base_.base.seq) return false;
        base_ = f;
        on_tick(f.base);
        return true;
    }
    void on_drop(uint64_t seq) { if (seq > dropped_seq_) dropped_seq_ = seq; }
    RiskState state(int64_t now) const {
        RiskState r;
        if (!base_.base.seq) { r.reason = 1; return r; }
        const Market& b = base_.base.mkt;
        const double dS = latest_.mkt.spot - b.spot;
        r.price = base_.g.price + base_.g.delta * dS + 0.5 * base_.g.gamma * dS * dS;
        r.delta = base_.g.delta + base_.g.gamma * dS;
        r.gamma = base_.g.gamma;
        r.market_version = latest_.seq;
        r.pricing_version = base_.base.seq;
        r.calc_ns = now;
        r.reason = latest_.mkt.vol != b.vol || latest_.mkt.rate != b.rate ? 2
                 : std::fabs(dS) > lim_.max_move * b.spot ? 3
                 : now - base_.base.recv_ns > lim_.max_age_ns ? 4
                 : latest_.seq < dropped_seq_ ? 5 : 0;
        r.reliable = r.reason == 0;
        return r;
    }
};

}  // namespace risk
