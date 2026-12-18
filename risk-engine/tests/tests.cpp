#include <set>
#include <atomic>
#include <mutex>
#include <thread>
#include <cstdio>
#include <thread>
#include "book.hpp"
#include "market.hpp"
#include "shm.hpp"
#include "spsc.hpp"
using namespace risk;

static int failures = 0;
#define CHECK(x) do { if (!(x)) { printf("FAIL line %d: %s\n", __LINE__, #x); ++failures; } } while (0)

int main() {
    const Contract c;
    const Market m;
    const Greeks t = tree_price(c, m, 10000);
    CHECK(std::fabs(t.price - 4.478) < 0.002);
    McConfig cfg;
    cfg.train_paths = cfg.price_paths = 50000;
    const Greeks a = mc_price(c, m, cfg);
    CHECK(std::fabs(a.price - t.price) < 0.05);
    CHECK(std::fabs(a.delta - t.delta) < 0.03);
    cfg.threads = 3;
    CHECK(mc_price(c, m, cfg).price == a.price);                 // same answer on any thread count

    static SpscQueue<int, 8> q;
    int v;
    CHECK(!q.pop(v));
    for (int i = 0; i < 8; ++i) CHECK(q.push(i));
    CHECK(!q.push(8));
    for (int i = 0; i < 8; ++i) CHECK(q.pop(v) && v == i);
    static SpscQueue<int, 64> q2;
    std::thread producer([] { for (int i = 0; i < 200000;) { if (q2.push(i)) ++i; else std::this_thread::yield(); } });
    for (int i = 0; i < 200000;) { if (q2.pop(v)) { if (v != i) { CHECK(v == i); } ++i; } else std::this_thread::yield(); }
    producer.join();

    Sequencer s;
    CHECK(s.accept(1) && s.accept(2) && s.accept(5) && !s.accept(5) && !s.accept(3));
    CHECK(s.gaps == 2 && s.old == 2);
    Packet p{kMagic, kVersion, 1, 36, 0.2, 0.06};
    CHECK(valid(p, sizeof p) && !valid(p, 10));
    p.spot = -1;
    CHECK(!valid(p, sizeof p));

    Book b(Limits{0.01, 1000});
    CHECK(!b.state(0).reliable);                                  // nothing priced yet
    const Full f{{100, m, 0}, t, 0};
    CHECK(b.on_full(f));
    CHECK(b.state(10).reliable);
    b.on_tick({105, {36.2, 0.2, 0.06}, 10});
    RiskState r = b.state(10);
    CHECK(r.reliable && r.market_version == 105 && r.pricing_version == 100);
    CHECK(std::fabs(r.price - (t.price + t.delta * 0.2 + 0.5 * t.gamma * 0.04)) < 1e-9);
    CHECK(!b.on_full({{90, m, 0}, t, 0}));                        // older result rejected
    CHECK(!b.state(2000).reliable);                               // too old
    b.on_tick({106, {38.0, 0.2, 0.06}, 10});
    CHECK(!b.state(10).reliable);                                 // moved too far
    b.on_tick({107, {36.0, 0.3, 0.06}, 10});
    CHECK(!b.state(10).reliable);                                 // volatility changed
    b.on_tick({108, m, 10});
    b.on_drop(110);
    CHECK(!b.state(10).reliable);                                 // lost the newest update
    b.on_tick({111, m, 10});
    CHECK(b.state(10).reliable);

    // Book: totals are the quantity-weighted sum of the single options.
    Contract k36 = c;
    k36.strike = 36;
    const Greeks one = mc_price(c, m, cfg), two = mc_price(k36, m, cfg);
    const Greeks both = mc_book(c, m, cfg, {{40, 2}, {36, -1}});
    CHECK(std::fabs(both.price - (2 * one.price - two.price)) < 1e-9);
    CHECK(std::fabs(both.delta - (2 * one.delta - two.delta)) < 1e-9);

    CHECK(mc_book(c, m, cfg, {{40, 1}, {40, -1}}).stderr_ == 0);   // a hedged book has no error

    // QR and normal equations agree, including on a narrow bucket.
    std::vector<double> x, y;
    for (int i = 0; i < 1000; ++i) {
        x.push_back(0.9 + 1e-5 * i);
        y.push_back(2 - 3 * x.back() + 5 * x.back() * x.back());
    }
    for (bool qr : {false, true}) {
        const Bucket k = fit(x.data(), y.data(), 1000, qr);
        for (double at : {0.9, 0.905, 0.91})
            CHECK(std::fabs(k.a + k.b * at + k.c * at * at - (2 - 3 * at + 5 * at * at)) < 1e-9);
    }

    // Tree: one exercise date is a European put, which has a closed form.
    Contract euro = c;
    euro.dates = 1;
    auto cdf = [](double z) { return 0.5 * std::erfc(-z / std::sqrt(2.0)); };
    const double d1 = (std::log(36.0 / 40) + (0.06 + 0.02) * 1) / 0.2, d2 = d1 - 0.2;
    CHECK(std::fabs(tree_price(euro, m, 5000).price - (40 * std::exp(-0.06) * cdf(-d2) - 36 * cdf(-d1))) < 0.002);
    Contract few = c;
    few.dates = 5;
    CHECK(tree_price(euro, m, 5000).price < tree_price(few, m, 5000).price);
    CHECK(tree_price(few, m, 5000).price < t.price);              // more exercise dates, more value
    bool threw = false;
    try { tree_price(c, {36, 0.0, 0.06}, 100); } catch (const std::invalid_argument&) { threw = true; }
    CHECK(threw);

    // Feed arbitration: order, duplicates, gaps, one feed dying, both dying, recovery.
    {
        const int64_t ms = 1'000'000, lim = 500 * ms;
        Arbiter a;
        CHECK(a.on_packet(0, 1, 0));                              // A arrives first
        CHECK(!a.on_packet(1, 1, 1));                             // B's copy is a duplicate
        CHECK(a.on_packet(1, 2, 2));                              // now B arrives first
        CHECK(!a.on_packet(0, 2, 3));
        CHECK(a.feed[0].first == 1 && a.feed[1].first == 1);
        CHECK(!a.on_packet(0, 1, 4));                             // out of order on A
        CHECK(a.feed[0].seq.old == 1);
        CHECK(a.on_packet(0, 5, 5));                              // 3 and 4 missing
        CHECK(a.seq.gaps == 2 && a.feed[0].seq.gaps == 2 && a.feed[1].seq.gaps == 0);
        uint64_t n = 5;
        for (int64_t t = 10; t <= 2000; t += 10) a.on_packet(1, ++n, t * ms);     // only B keeps talking
        CHECK(a.feed_down(0, 2000 * ms, lim) && !a.feed_down(1, 2000 * ms, lim));
        CHECK(!a.both_silent(2000 * ms, lim));
        CHECK(a.both_silent(3000 * ms, lim));                     // B quiet for a second as well
        CHECK(!a.feed_down(0, 3000 * ms, lim));                   // nothing to fail over to
        CHECK(!a.on_packet(0, 7, 3000 * ms));                     // A returns with old data: ignored
        CHECK(!a.both_silent(3000 * ms, lim));                    // but it is alive again
        CHECK(a.on_packet(0, n + 1, 3001 * ms));                  // and its new data is used
        Arbiter late;                                             // a feed that never starts
        late.on_packet(1, 1, 1 * ms);                             // (the real clock never reads 0)
        CHECK(!late.feed_down(0, 100 * ms, lim));
        late.on_packet(1, 2, 550 * ms);
        CHECK(late.feed_down(0, 600 * ms, lim));
    }

    // Validation: bad inputs throw, they never crash or divide by zero.
    auto throws = [](auto f) { try { f(); } catch (const std::invalid_argument&) { return true; } return false; };
    Contract zero = c;
    zero.dates = 0;
    CHECK(throws([&] { tree_price(zero, m, 100); }));
    zero = c; zero.strike = -1;
    CHECK(throws([&] { tree_price(zero, m, 100); }));
    zero = c; zero.maturity = 0;
    CHECK(throws([&] { tree_price(zero, m, 100); }));
    CHECK(throws([&] { tree_price(c, {0, 0.2, 0.06}, 100); }));
    CHECK(throws([&] { tree_price(c, {36, 0.2, 5.0}, 100); }));
    CHECK(throws([&] { tree_price(c, m, 0); }));
    McConfig bad = cfg;
    bad.price_paths = 0;
    CHECK(throws([&] { mc_price(c, m, bad); }));
    bad = cfg; bad.threads = 0;
    CHECK(throws([&] { mc_price(c, m, bad); }));
    bad = cfg; bad.bump = 0;
    CHECK(throws([&] { mc_price(c, m, bad); }));
    CHECK(throws([&] { mc_book(c, m, cfg, {}); }));
    CHECK(throws([&] { mc_book(c, m, cfg, {{-5, 1}}); }));

    // Memory budget: sizes are checked before anything is allocated.
    {
        auto overflow = [](auto f) { try { f(); } catch (const std::overflow_error&) { return true; } catch (...) {} return false; };
        auto too_big = [](auto f) { try { f(); } catch (const std::length_error&) { return true; } catch (...) {} return false; };
        CHECK(checked_mul(3, 4) == 12 && checked_mul(0, SIZE_MAX) == 0 && checked_add(1, 2) == 3);
        CHECK(overflow([] { checked_mul(SIZE_MAX / 2 + 1, 2); }));
        CHECK(overflow([] { checked_mul(SIZE_MAX, SIZE_MAX); }));
        CHECK(overflow([] { checked_add(SIZE_MAX, 1); }));
        CHECK(overflow([] { matrix_bytes(SIZE_MAX / 4, 8); }));
        CHECK(overflow([] { matrix_bytes(1000, SIZE_MAX / 1000); }));

        // 1000 dates x 10 million paths fits in 64 bits but not in the default budget: refused at once.
        Contract wide = c;
        wide.dates = 1000;
        McConfig big;
        big.train_paths = big.price_paths = 10'000'000;
        const int64_t t0 = now_ns();
        CHECK(too_big([&] { mc_price(wide, m, big); }));
        CHECK(too_big([&] { simulate(wide, m, 10'000'000, 1, 1); }));
        CHECK(now_ns() - t0 < 500'000'000);                          // refused, not attempted

        // Book level: many options in flight with big training sets, and a book of 1000 positions.
        McConfig busy;
        busy.train_paths = 5'000'000;
        busy.price_paths = 1000;
        busy.threads = 256;
        CHECK(too_big([&] { mc_book(c, m, busy, std::vector<Position>(1000, {40, 1})); }));
        CHECK(plan_memory(c, busy, 1000).concurrent == 256 && plan_memory(c, busy, 1).concurrent == 1);
        // Memory follows the options in flight, not the number of positions.
        McConfig mid;
        mid.threads = 4;
        CHECK(plan_memory(c, mid, 10000).total - plan_memory(c, mid, 4).total < kMiB);      // positions cost bytes, not megabytes
        CHECK(plan_memory(c, mid, 2).concurrent == 2 && plan_memory(c, mid, 9999).concurrent == 4);

        // The budget is exact, and a run inside it gives the same answer as under the default budget.
        McConfig exact = cfg;
        exact.threads = 2;
        const MemoryPlan plan = plan_memory(c, exact, 2);
        const std::vector<Position> two = {{36, 1}, {40, -2}};
        const Greeks reference = mc_book(c, m, exact, two);
        exact.memory_budget = plan.total;
        const Greeks at_limit = mc_book(c, m, exact, two);
        CHECK(at_limit.price == reference.price && at_limit.delta == reference.delta &&
              at_limit.gamma == reference.gamma && at_limit.stderr_ == reference.stderr_);
        exact.memory_budget = plan.total - 1;
        CHECK(too_big([&] { mc_book(c, m, exact, two); }));
        exact.memory_budget = 1000;                                   // below the allowed minimum
        CHECK(throws([&] { mc_book(c, m, exact, two); }));
        CHECK(throws([&] { simulate(c, m, 0, 1, 1); }));

        // Measured peak growth stays under the estimate (Linux).
        auto peak_kb = [] {
            long v = 0;
            if (FILE* f = fopen("/proc/self/status", "r")) {
                char line[256];
                while (fgets(line, sizeof line, f))
                    if (sscanf(line, "VmHWM: %ld kB", &v) == 1) break;
                fclose(f);
            }
            return v;
        };
        McConfig meas;
        meas.train_paths = meas.price_paths = 100000;
        meas.threads = 2;
        // Sanitizer runtimes add their own memory, so peak RSS cannot be compared with the model there.
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_THREAD__)
        const long before = 0;
#else
        const long before = peak_kb();
#endif
        mc_book(c, m, meas, {{36, 1}, {40, 1}, {44, 1}});
        const long grew = (peak_kb() - before) * 1024;
        CHECK(before == 0 || grew <= static_cast<long>(plan_memory(c, meas, 3).total));
    }

    // Worker threads: never more than there are chunks of work, and the answer never depends on the thread count.
    {
        CHECK(workers_for(1000, 256) == 1);                       // one chunk: no extra threads
        CHECK(workers_for(kChunk, 256) == 1);
        CHECK(workers_for(kChunk + 1, 256) == 2);
        CHECK(workers_for(10 * kChunk, 4) == 4);
        CHECK(workers_for(0, 8) == 1 && workers_for(5, 1) == 1);
        std::atomic<int> started{0}, calls{0};
        std::mutex ids_m;
        std::set<std::thread::id> ids;
        parallel_chunks(1000, 256, [&](int, int, int) { ++calls; std::lock_guard<std::mutex> l(ids_m); ids.insert(std::this_thread::get_id()); });
        CHECK(calls == 1 && ids.size() == 1);                     // 255 idle threads used to be created here
        ids.clear();
        calls = 0;
        parallel_chunks(3 * kChunk + 5, 256, [&](int, int, int) { ++calls; std::lock_guard<std::mutex> l(ids_m); ids.insert(std::this_thread::get_id()); });
        CHECK(calls == 4 && ids.size() <= 4);
        McConfig few;                                              // few paths, many threads: same price as one thread
        few.train_paths = few.price_paths = 1000;
        few.threads = 1;
        const Greeks one = mc_price(c, m, few);
        for (int t : {2, 8, 64, 256}) {
            few.threads = t;
            const Greeks g = mc_price(c, m, few);
            CHECK(g.price == one.price && g.delta == one.delta && g.gamma == one.gamma);
        }
        const std::vector<Position> two = {{36, 1}, {40, 2}};
        few.threads = 1;
        const Greeks b1 = mc_book(c, m, few, two);
        few.threads = 256;
        CHECK(mc_book(c, m, few, two).price == b1.price);
    }

    // Monte Carlo against the tree across spots and volatilities.
    {
        McConfig k;
        k.train_paths = k.price_paths = 30000;
        k.threads = 2;
        for (double spot : {36.0, 40.0, 44.0})
            for (double vol : {0.2, 0.4}) {
                const Market mk{spot, vol, 0.06};
                const double tree = tree_price(c, mk, 4000).price;
                const Greeks g = mc_price(c, mk, k);
                if (std::fabs(g.price - tree) > 3 * g.stderr_ + 0.02) {
                    printf("spot %.0f vol %.1f: tree %.4f mc %.4f +/- %.4f\n", spot, vol, tree, g.price, g.stderr_);
                    CHECK(false);
                }
            }
    }

    // Seqlock: a reader must never see fields from two different writes.
    static SeqSlot slot;
    RiskState seen;
    CHECK(!slot.read(seen));                                       // nothing written yet
    std::atomic<bool> done{false};
    std::atomic<int> torn{0};
    std::vector<std::thread> readers;
    for (int i = 0; i < 3; ++i)
        readers.emplace_back([&] {
            RiskState got;
            double last = 0;
            while (!done) {
                if (slot.read(got)) {
                    if (got.price != got.delta || got.price != got.gamma || got.price < last) ++torn;
                    last = got.price;
                }
            }
        });
    for (int i = 1; i <= 500000; ++i) {
        RiskState w;
        w.price = w.delta = w.gamma = i;
        slot.write(w);
    }
    done = true;
    for (auto& r : readers) r.join();
    CHECK(torn == 0);
    CHECK(slot.read(seen) && seen.price == 500000);

    // ---- Greeks: are they trustworthy? ----
    {
        auto bs = [](const Contract& k, const Market& x, double& price, double& delta, double& gamma) {
            const double sd = x.vol * std::sqrt(k.maturity);
            const double d1 = (std::log(x.spot / k.strike) + (x.rate + 0.5 * x.vol * x.vol) * k.maturity) / sd, d2 = d1 - sd;
            auto N = [](double v) { return 0.5 * std::erfc(-v / std::sqrt(2.0)); };
            price = k.strike * std::exp(-x.rate * k.maturity) * N(-d2) - x.spot * N(-d1);
            delta = N(d1) - 1;
            gamma = std::exp(-0.5 * d1 * d1) / std::sqrt(2 * M_PI) / (x.spot * sd);
        };
        // One exercise date is a European put, so the engine must reproduce Black-Scholes in price, delta and gamma,
        // within sampling error, across volatilities, maturities and moneyness.
        struct Case { double vol, maturity, strike, spot; };
        for (const Case& k : {Case{0.2, 1, 40, 36}, Case{0.4, 2, 36, 36}, Case{0.1, 0.25, 35, 36}, Case{0.3, 0.5, 30, 36}, Case{0.25, 5, 50, 36}}) {
            Contract e; e.dates = 1; e.maturity = k.maturity; e.strike = k.strike;
            Market x; x.vol = k.vol; x.spot = k.spot;
            McConfig cfg; cfg.train_paths = cfg.price_paths = 100000; cfg.bump = 0.01;
            const Greeks g = mc_price(e, x, cfg);
            double p, d, gm;
            bs(e, x, p, d, gm);
            CHECK(g.stderr_ > 0 && g.delta_stderr > 0 && g.gamma_stderr > 0);
            CHECK(std::fabs(g.price - p) <= 4 * g.stderr_);
            CHECK(std::fabs(g.delta - d) <= 4 * g.delta_stderr + 0.002);     // + a small allowance for the finite-difference bias at 1%
            CHECK(std::fabs(g.gamma - gm) <= 4 * g.gamma_stderr + 0.002);
        }
        // The reported delta error must match the spread seen across independent seeds (the error bar means what it says).
        {
            Contract e; Market x;
            McConfig cfg; cfg.train_paths = cfg.price_paths = 30000; cfg.bump = 0.02;
            double s1 = 0, s2 = 0, se = 0;
            const int runs = 14;
            for (int seed = 1; seed <= runs; ++seed) {
                cfg.seed = seed;
                const Greeks g = mc_price(e, x, cfg);
                s1 += g.delta; s2 += g.delta * g.delta; se += g.delta_stderr;
            }
            const double spread = std::sqrt(std::max(s2 - s1 * s1 / runs, 0.0) / (runs - 1)), reported = se / runs;
            CHECK(reported > 0.5 * spread && reported < 2.0 * spread);
        }
        // Edge cases stay finite: very short maturity, deep in and out of the money, high volatility, many exercise dates.
        for (const Case& k : {Case{0.2, 0.05, 40, 36}, Case{0.2, 1, 5, 36}, Case{0.2, 1, 400, 36}, Case{1.5, 1, 40, 36}, Case{0.2, 10, 40, 36}}) {
            Contract e; e.maturity = k.maturity; e.strike = k.strike; e.dates = k.maturity < 0.1 ? 3 : 24;
            Market x; x.vol = k.vol; x.spot = k.spot;
            McConfig cfg; cfg.train_paths = cfg.price_paths = 20000;
            const Greeks g = mc_price(e, x, cfg);
            CHECK(std::isfinite(g.price) && std::isfinite(g.delta) && std::isfinite(g.gamma) && std::isfinite(g.delta_stderr) && std::isfinite(g.gamma_stderr));
            CHECK(g.price >= 0 && g.delta <= 1e-9 && g.price >= std::max(0.0, e.strike - x.spot) * 0.95);   // a put is worth at least its intrinsic value
        }
    }

    printf(failures ? "%d test(s) failed\n" : "all tests passed\n", failures);
    return failures != 0;
}
