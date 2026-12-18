// Phases 1-2: Bermudan put under Black-Scholes.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <numeric>
#include <random>
#include <cstdio>
#include <exception>
#include <limits>
#include <stdexcept>
#include <thread>
#include <vector>

namespace risk {

struct Contract { double strike = 40, maturity = 1; int dates = 50; };
struct Market   { double spot = 36, vol = 0.2, rate = 0.06; };
struct Greeks   { double price = 0, delta = 0, gamma = 0, stderr_ = 0, delta_stderr = 0, gamma_stderr = 0; };

inline void check(bool ok, const char* what) { if (!ok) throw std::invalid_argument(what); }
inline void validate(const Contract& c) {
    check(std::isfinite(c.strike) && c.strike > 0, "strike must be positive");
    check(std::isfinite(c.maturity) && c.maturity > 0 && c.maturity <= 50, "maturity must be in (0, 50] years");
    check(c.dates >= 1 && c.dates <= 1000, "exercise dates must be 1 to 1000");
}
inline void validate(const Market& m) {
    check(std::isfinite(m.spot) && m.spot > 0, "spot must be positive");
    check(std::isfinite(m.vol) && m.vol > 0 && m.vol < 5, "volatility must be in (0, 5)");
    check(std::isfinite(m.rate) && std::fabs(m.rate) < 1, "rate must be in (-1, 1)");
}

// Binomial (CRR) tree. Two extra steps in front give delta and gamma at time zero.
inline Greeks tree_price(const Contract& c, const Market& m, int steps = 5000) {
    validate(c);
    validate(m);
    check(steps >= 1 && steps <= 100000, "tree steps must be 1 to 100000");
    steps = std::max(1, steps / c.dates) * c.dates;      // exercise dates fall on tree steps
    const int per = steps / c.dates, total = steps + 2;
    const double dt = c.maturity / steps, u = std::exp(m.vol * std::sqrt(dt)), d = 1 / u;
    const double disc = std::exp(-m.rate * dt), p = (std::exp(m.rate * dt) - d) / (u - d);
    check(p > 0 && p < 1, "tree: too few steps for this rate and volatility");
    std::vector<double> v(total + 1), spot(total + 1);
    spot[0] = m.spot * std::pow(d, total);
    for (int j = 1; j <= total; ++j) spot[j] = spot[j - 1] * u * u;
    for (int j = 0; j <= total; ++j) v[j] = std::max(c.strike - spot[j], 0.0);
    for (int n = total - 1; n >= 2; --n) {
        const int k = n - 2;                              // step relative to time zero
        const bool ex = k > 0 && k % per == 0;
        for (int j = 0; j <= n; ++j) {
            spot[j] *= u;                                 // node (n, j) = node (n+1, j) * u
            v[j] = disc * (p * v[j + 1] + (1 - p) * v[j]);
            if (ex) v[j] = std::max(v[j], c.strike - spot[j]);
        }
    }
    const double su = m.spot * u * u, sd = m.spot * d * d;
    Greeks g;
    g.price = v[1];
    g.delta = (v[2] - v[0]) / (su - sd);
    g.gamma = ((v[2] - v[1]) / (su - m.spot) - (v[1] - v[0]) / (m.spot - sd)) / (0.5 * (su - sd));
    return g;
}

// Exercise boundary of the tree: for each exercise date, the highest spot at which exercising beats
// continuing. 0 means exercise was never optimal at that date. The last date is the strike.
inline std::vector<double> tree_boundary(const Contract& c, const Market& m, int steps = 5000) {
    validate(c);
    validate(m);
    check(steps >= 1 && steps <= 100000, "tree steps must be 1 to 100000");
    steps = std::max(1, steps / c.dates) * c.dates;
    const int per = steps / c.dates;
    const double dt = c.maturity / steps, u = std::exp(m.vol * std::sqrt(dt)), d = 1 / u;
    const double disc = std::exp(-m.rate * dt), p = (std::exp(m.rate * dt) - d) / (u - d);
    check(p > 0 && p < 1, "tree: too few steps for this rate and volatility");
    std::vector<double> v(steps + 1), spot(steps + 1), boundary(c.dates, 0.0);
    spot[0] = m.spot * std::pow(d, steps);
    for (int j = 1; j <= steps; ++j) spot[j] = spot[j - 1] * u * u;
    for (int j = 0; j <= steps; ++j) v[j] = std::max(c.strike - spot[j], 0.0);
    boundary[c.dates - 1] = c.strike;
    for (int n = steps - 1; n >= 1; --n) {
        const bool ex = n % per == 0;
        double top = 0;
        for (int j = 0; j <= n; ++j) {
            spot[j] *= u;
            const double cont = disc * (p * v[j + 1] + (1 - p) * v[j]);
            const double now = c.strike - spot[j];
            if (ex && now > cont && now > 0) { v[j] = now; top = std::max(top, spot[j]); }
            else v[j] = cont;
        }
        if (ex) boundary[n / per - 1] = top;
    }
    return boundary;
}

// Own Box-Muller so results do not depend on the standard library.
class Normal {
    std::mt19937_64 rng_;
    double spare_ = 0;
    bool has_ = false;
    double uniform() { return ((rng_() >> 11) + 0.5) * 0x1.0p-53; }
public:
    explicit Normal(uint64_t seed) : rng_(seed) {}
    double operator()() {
        if (has_) { has_ = false; return spare_; }
        const double r = std::sqrt(-2 * std::log(uniform())), a = 6.283185307179586 * uniform();
        spare_ = r * std::sin(a);
        has_ = true;
        return r * std::cos(a);
    }
};

// ---- memory accounting: every size is computed with overflow checks before anything is allocated ----
inline size_t checked_mul(size_t a, size_t b) {
    if (a != 0 && b > std::numeric_limits<size_t>::max() / a) throw std::overflow_error("size multiplication overflows");
    return a * b;
}
inline size_t checked_add(size_t a, size_t b) {
    if (b > std::numeric_limits<size_t>::max() - a) throw std::overflow_error("size addition overflows");
    return a + b;
}
constexpr size_t kMiB = size_t(1) << 20;
constexpr size_t kDefaultMemoryBudget = size_t(2048) * kMiB;
// Bytes in one simulated matrix: dates rows of `paths` doubles, plus the row headers.
inline size_t matrix_bytes(size_t dates, size_t paths) {
    return checked_add(checked_mul(checked_mul(dates, paths), sizeof(double)), checked_mul(dates, 3 * sizeof(void*)));
}
[[noreturn]] inline void over_budget(const char* what, size_t need, size_t budget) {
    char text[160];
    snprintf(text, sizeof text, "%s needs about %zu MiB, over the memory budget of %zu MiB", what, need / kMiB, budget / kMiB);
    throw std::length_error(text);
}

struct McConfig {
    int train_paths = 100000, price_paths = 100000;
    int buckets = 10;            // 1 = one global polynomial, for comparison
    int threads = 1;
    uint64_t seed = 42;
    bool qr = false;             // Householder QR instead of normal equations
    size_t memory_budget = kDefaultMemoryBudget;   // bytes; a run that would need more is refused
    double bump = 0.05;          // relative spot bump; smaller bumps make gamma very noisy
};

inline void validate(const McConfig& k) {
    check(k.train_paths >= 100 && k.train_paths <= 10'000'000, "train_paths must be 100 to 10 million");
    check(k.price_paths >= 100 && k.price_paths <= 10'000'000, "price_paths must be 100 to 10 million");
    check(k.buckets >= 1 && k.buckets <= 100, "buckets must be 1 to 100");
    check(k.threads >= 1 && k.threads <= 256, "threads must be 1 to 256");
    check(std::isfinite(k.bump) && k.bump > 0 && k.bump <= 0.5, "bump must be in (0, 0.5]");
    check(k.memory_budget >= 16 * kMiB && k.memory_budget <= (size_t(1) << 40), "memory budget must be 16 MiB to 1 TiB");
}

// Work is split into fixed chunks, so the answer is the same for any thread count.
constexpr int kChunk = 4096;
template <class F> void parallel_chunks(int n, int threads, F f) {
    const int chunks = (n + kChunk - 1) / kChunk;
    const int workers = std::max(1, std::min(threads, chunks));   // never more threads than chunks of work
    auto work = [&](int first) {
        for (int c = first; c < chunks; c += workers) f(c, c * kChunk, std::min(n, (c + 1) * kChunk));
    };
    std::vector<std::thread> pool;
    for (int t = 1; t < workers; ++t) pool.emplace_back(work, t);
    work(0);
    for (auto& t : pool) t.join();
}
// How many threads parallel_chunks starts for n items (the caller's own thread included).
inline int workers_for(int n, int threads) { return std::max(1, std::min(threads, (std::max(n, 0) + kChunk - 1) / kChunk)); }

// What a book run will hold at its peak, worst case. The book is priced `concurrent` options at a time,
// so memory depends on the thread count and the path counts, not on how many positions there are.
struct MemoryPlan {
    size_t train_matrix = 0, price_matrix = 0, per_option = 0, portfolio = 0, scratch = 0, counted = 0, allowance = 0, total = 0;
    int concurrent = 1;
};
constexpr size_t kTrainBytesNormal = 48, kTrainBytesQr = 80;   // bytes per training path, derived in plan_memory
constexpr size_t kBucketBytes = 32;                       // checked against sizeof(Bucket) below
inline MemoryPlan plan_memory(const Contract& c, const McConfig& k, size_t positions) {
    validate(c);
    validate(k);
    check(positions >= 1 && positions <= 10000, "book must hold 1 to 10000 positions");
    MemoryPlan p;
    p.concurrent = static_cast<int>(std::min<size_t>(k.threads, positions));
    p.train_matrix = matrix_bytes(c.dates, k.train_paths);
    p.price_matrix = matrix_bytes(c.dates, k.price_paths);
    // Per option in flight, every allocation made by train() at its worst case (every training path in the
    // money, so n = train_paths, and a single bucket, so a fit sees all n points). Each vector is reserved to
    // n up front, so none of them can grow past it:
    //   cash                     8n   vector<double>
    //   itm                     16n   vector<pair<double,int>>
    //   x, y                    16n   two vector<double>
    //   fit(): u                 8n   scaled inputs
    //   normal equations        none beyond a few stack doubles          -> 48n
    //   QR: matrix a (3 columns) 24n  and right-hand side b 8n            -> 80n
    // plus one value per pricing path, and the fitted policy: dates x buckets x 32 bytes (reserved exactly).
    const size_t training = checked_mul(k.train_paths, k.qr ? kTrainBytesQr : kTrainBytesNormal);
    const size_t values = checked_mul(k.price_paths, sizeof(double));
    const size_t policy = checked_add(checked_mul(checked_mul(c.dates, k.buckets), kBucketBytes), checked_mul(c.dates, 3 * sizeof(void*)));
    p.per_option = checked_add(checked_add(training, values), policy);
    p.portfolio = checked_add(values, checked_mul(positions, 4 * sizeof(double)));    // sum per path, one Greeks per position
    p.scratch = checked_mul(k.threads, checked_mul(size_t(4096), 2 * sizeof(double)));   // one chunk per thread
    const size_t counted = checked_add(checked_add(p.train_matrix, p.price_matrix),
                                       checked_add(checked_mul(p.concurrent, p.per_option), checked_add(p.portfolio, p.scratch)));
    p.counted = counted;
    p.allowance = checked_add(counted / 8, 16 * kMiB);        // allocator overhead, fragmentation, thread stacks
    p.total = checked_add(counted, p.allowance);
    return p;
}

// growth[d][i] = S(t_d)/S(0) for path i
inline std::vector<std::vector<double>> simulate(const Contract& c, const Market& m, int paths,
                                                 uint64_t seed, int threads,
                                                 size_t budget = kDefaultMemoryBudget) {
    validate(c);
    validate(m);
    check(paths >= 1 && threads >= 1, "paths and threads must be positive");
    const size_t need = matrix_bytes(c.dates, static_cast<size_t>(paths));
    if (need > budget) over_budget("the path matrix", need, budget);
    const double dt = c.maturity / c.dates;
    const double drift = (m.rate - 0.5 * m.vol * m.vol) * dt, diff = m.vol * std::sqrt(dt);
    std::vector<std::vector<double>> g(c.dates, std::vector<double>(paths));
    parallel_chunks(paths, threads, [&](int chunk, int lo, int hi) {
        Normal z(seed + 0x9E3779B97F4A7C15ULL * (chunk + 1));
        std::vector<double> x(hi - lo, 0.0);
        for (int d = 0; d < c.dates; ++d) {
            for (auto& xi : x) xi += drift + diff * z();
            double* out = g[d].data() + lo;
            const int n = hi - lo;
            for (int i = 0; i < n; ++i) out[i] = std::exp(x[i]);   // vectorised in the SIMD build
        }
    });
    return g;
}

struct Bucket { double upper, a, b, c; };
static_assert(sizeof(Bucket) == kBucketBytes, "memory plan assumes 32-byte buckets");                 // continuation = a + b x + c x^2
using Policy = std::vector<std::vector<Bucket>>;          // one list per exercise date

// Least squares y ~ a + b u + c u^2, where u is x centred and scaled to about [-1, 1].
// Centring matters: in a narrow bucket 1, x and x^2 are almost collinear.
inline bool solve_normal(const double* u, const double* y, int n, double out[3]) {
    double s[5] = {}, t[3] = {};
    for (int i = 0; i < n; ++i) {
        double p = 1;
        for (int k = 0; k < 5; ++k, p *= u[i]) { s[k] += p; if (k < 3) t[k] += p * y[i]; }
    }
    double m[3][4] = {{s[0], s[1], s[2], t[0]}, {s[1], s[2], s[3], t[1]}, {s[2], s[3], s[4], t[2]}};
    for (int col = 0; col < 3; ++col) {
        if (m[col][col] < 1e-10 * n) return false;          // rank deficient
        for (int row = col + 1; row < 3; ++row) {
            const double f = m[row][col] / m[col][col];
            for (int k = col; k < 4; ++k) m[row][k] -= f * m[col][k];
        }
    }
    out[2] = m[2][3] / m[2][2];
    out[1] = (m[1][3] - m[1][2] * out[2]) / m[1][1];
    out[0] = (m[0][3] - m[0][1] * out[1] - m[0][2] * out[2]) / m[0][0];
    return true;
}

inline bool solve_qr(const double* u, const double* y, int n, double out[3]) {
    std::vector<double> a(3 * n), b(y, y + n);              // columns 1, u, u^2
    for (int i = 0; i < n; ++i) { a[i] = 1; a[n + i] = u[i]; a[2 * n + i] = u[i] * u[i]; }
    double diag[3];
    for (int k = 0; k < 3; ++k) {                           // Householder reflections
        double* col = a.data() + k * n;
        double norm = 0;
        for (int i = k; i < n; ++i) norm += col[i] * col[i];
        norm = std::sqrt(norm);
        if (norm < 1e-5 * std::sqrt(double(n))) return false;
        diag[k] = col[k] > 0 ? -norm : norm;
        col[k] -= diag[k];
        double vv = 0;
        for (int i = k; i < n; ++i) vv += col[i] * col[i];
        auto reflect = [&](double* z) {
            double dot = 0;
            for (int i = k; i < n; ++i) dot += col[i] * z[i];
            for (int i = k; i < n; ++i) z[i] -= 2 * dot / vv * col[i];
        };
        for (int j = k + 1; j < 3; ++j) reflect(a.data() + j * n);
        reflect(b.data());
    }
    out[2] = b[2] / diag[2];
    out[1] = (b[1] - a[2 * n + 1] * out[2]) / diag[1];
    out[0] = (b[0] - a[n] * out[1] - a[2 * n] * out[2]) / diag[0];
    return true;
}

inline Bucket fit(const double* x, const double* y, int n, bool qr) {
    const auto mm = std::minmax_element(x, x + n);
    const double mid = 0.5 * (*mm.first + *mm.second);
    const double half = std::max(0.5 * (*mm.second - *mm.first), 1e-12);
    std::vector<double> u(n);
    for (int i = 0; i < n; ++i) u[i] = (x[i] - mid) / half;
    double k[3];
    if (!(qr ? solve_qr : solve_normal)(u.data(), y, n, k))
        return {0, std::accumulate(y, y + n, 0.0) / std::max(n, 1), 0, 0};   // fall back to the mean
    const double b = k[1] / half, c = k[2] / (half * half);                  // back to powers of x
    return {0, k[0] - b * mid + c * mid * mid, b - 2 * c * mid, c};
}

// Longstaff-Schwartz backward pass with equal-count buckets over in-the-money paths.
using Paths = std::vector<std::vector<double>>;

inline Policy train(const Contract& c, const Market& m, const McConfig& cfg, const Paths& g) {
    const int n = cfg.train_paths, last = c.dates - 1;
    const double disc = std::exp(-m.rate * c.maturity / c.dates);
    std::vector<double> cash(n), x, y;
    x.reserve(n);                                         // reserved once, so the memory plan's bound is exact
    y.reserve(n);
    for (int i = 0; i < n; ++i) cash[i] = std::max(c.strike - m.spot * g[last][i], 0.0);
    Policy policy(c.dates);
    std::vector<std::pair<double, int>> itm;
    itm.reserve(n);
    for (int d = last - 1; d >= 0; --d) {
        itm.clear();
        for (int i = 0; i < n; ++i) {
            cash[i] *= disc;
            const double s = m.spot * g[d][i];
            if (s < c.strike) itm.emplace_back(s / c.strike, i);
        }
        if (itm.size() < 30) continue;                    // too little data: never exercise here
        const int count = static_cast<int>(itm.size());
        const int nb = std::max(1, std::min(cfg.buckets, count / 100));   // merge sparse buckets
        // Buckets only need to be separated, not sorted: partition at each boundary.
        for (int b = 1, from = 0; b < nb; ++b) {
            const int cut = static_cast<int>(int64_t(count) * b / nb);
            std::nth_element(itm.begin() + from, itm.begin() + cut, itm.end());
            from = cut;
        }
        x.resize(count);
        y.resize(count);
        for (int k = 0; k < count; ++k) { x[k] = itm[k].first; y[k] = cash[itm[k].second]; }
        policy[d].reserve(nb);
        for (int b = 0; b < nb; ++b) {
            const int lo = static_cast<int>(int64_t(count) * b / nb);
            const int hi = static_cast<int>(int64_t(count) * (b + 1) / nb);
            Bucket k = fit(x.data() + lo, y.data() + lo, hi - lo, cfg.qr);
            k.upper = b == nb - 1 ? 1e300 : *std::max_element(x.begin() + lo, x.begin() + hi);
            policy[d].push_back(k);
            for (int j = lo; j < hi; ++j) {
                const double payoff = c.strike * (1 - x[j]);
                if (payoff > k.a + k.b * x[j] + k.c * x[j] * x[j]) cash[itm[j].second] = payoff;
            }
        }
    }
    return policy;
}

// Continuation value the policy assigns to x = spot / strike on date d (NaN if it never exercises there).
inline double continuation(const Policy& policy, int d, double x) {
    if (policy[d].empty()) return std::nan("");
    size_t b = 0;
    while (x > policy[d][b].upper) ++b;
    const Bucket& k = policy[d][b];
    return k.a + k.b * x + k.c * x * x;
}

// Exercise boundary of the fitted policy, as a spot level per date (0 if it never exercises).
inline std::vector<double> policy_boundary(const Contract& c, const Policy& policy) {
    std::vector<double> out(c.dates, 0.0);
    out[c.dates - 1] = c.strike;
    for (int d = 0; d + 1 < c.dates; ++d)
        for (double x = 0.9995; x > 0.2; x -= 0.0005)
            if (c.strike * (1 - x) > continuation(policy, d, x)) { out[d] = x * c.strike; break; }
    return out;
}

// Root-mean-square error of the policy's continuation estimate against the cash flow that actually
// followed, over in-the-money paths. Run on the training paths it is the fit error; on fresh paths
// it is the out-of-sample error.
inline double regression_rmse(const Contract& c, const Market& m, const Policy& policy, const Paths& g) {
    const int n = static_cast<int>(g[0].size()), last = c.dates - 1;
    const double disc = std::exp(-m.rate * c.maturity / c.dates);
    std::vector<double> cash(n);
    for (int i = 0; i < n; ++i) cash[i] = std::max(c.strike - m.spot * g[last][i], 0.0);
    double sse = 0;
    long long count = 0;
    for (int d = last - 1; d >= 0; --d)
        for (int i = 0; i < n; ++i) {
            cash[i] *= disc;
            const double s = m.spot * g[d][i];
            if (s >= c.strike || policy[d].empty()) continue;
            const double cont = continuation(policy, d, s / c.strike), payoff = c.strike - s;
            sse += (cash[i] - cont) * (cash[i] - cont);
            ++count;
            if (payoff > cont) cash[i] = payoff;
        }
    return count ? std::sqrt(sse / count) : 0.0;
}

// Price on fresh paths. Bumped spots reuse the same paths and the same exercise policy.
inline Greeks price_with_policy(const Contract& c, const Market& m, const McConfig& cfg,
                                const Policy& policy, const Paths& g,
                                std::vector<double>* values = nullptr) {
    const int n = cfg.price_paths, last = c.dates - 1;
    std::vector<double> disc(c.dates);
    for (int d = 0; d < c.dates; ++d) disc[d] = std::exp(-m.rate * c.maturity * (d + 1) / c.dates);
    const double h = cfg.bump * m.spot, spots[3] = {m.spot - h, m.spot, m.spot + h};
    const int chunks = (n + kChunk - 1) / kChunk;
    std::vector<double> sum(3 * chunks, 0), sq(chunks, 0), dsum(chunks, 0), dsq(chunks, 0), gsum(chunks, 0), gsq(chunks, 0);
    parallel_chunks(n, cfg.threads, [&](int chunk, int lo, int hi) {
        for (int i = lo; i < hi; ++i) {
            double pv[3] = {0, 0, 0};
            for (int s = 0; s < 3; ++s) {
                double value = 0;
                for (int d = 0; d <= last; ++d) {
                    const double spot = spots[s] * g[d][i];
                    if (spot >= c.strike) continue;
                    const double payoff = c.strike - spot;
                    if (d < last) {
                        if (policy[d].empty()) continue;
                        const double x = spot / c.strike;
                        size_t b = 0;
                        while (x > policy[d][b].upper) ++b;
                        const Bucket& k = policy[d][b];
                        if (payoff <= k.a + k.b * x + k.c * x * x) continue;
                    }
                    value = payoff * disc[d];
                    break;
                }
                sum[3 * chunk + s] += value;
                pv[s] = value;
                if (s == 1) { sq[chunk] += value * value; if (values) (*values)[i] = value; }
            }
            // Per-path (pathwise common-random-number) delta and gamma, so their sampling error can be measured.
            const double dp = (pv[2] - pv[0]) / (2 * h), gp = (pv[2] - 2 * pv[1] + pv[0]) / (h * h);
            dsum[chunk] += dp; dsq[chunk] += dp * dp; gsum[chunk] += gp; gsq[chunk] += gp * gp;
        }
    });
    double v[3] = {}, q = 0;
    for (int k = 0; k < chunks; ++k) { for (int s = 0; s < 3; ++s) v[s] += sum[3 * k + s]; q += sq[k]; }
    for (double& vi : v) vi /= n;
    Greeks out;
    out.price = v[1];
    out.delta = (v[2] - v[0]) / (2 * h);
    out.gamma = (v[2] - 2 * v[1] + v[0]) / (h * h);
    out.stderr_ = std::sqrt(std::max(q / n - v[1] * v[1], 0.0) / n);
    double ds = 0, dq = 0, gs = 0, gq = 0;
    for (int k = 0; k < chunks; ++k) { ds += dsum[k]; dq += dsq[k]; gs += gsum[k]; gq += gsq[k]; }
    ds /= n; dq /= n; gs /= n; gq /= n;
    out.delta_stderr = std::sqrt(std::max(dq - ds * ds, 0.0) / n);
    out.gamma_stderr = std::sqrt(std::max(gq - gs * gs, 0.0) / n);
    return out;
}

struct Position { double strike, quantity; };

// A book of puts on one underlying: simulate once, then price `concurrent` options at a time.
// Each round's results are added into the portfolio in book order, so the answer does not depend on
// the thread count. `detail`, if given, receives the Greeks of every position.
inline Greeks mc_book(const Contract& c, const Market& m, McConfig cfg, const std::vector<Position>& book,
                      std::vector<Greeks>* detail = nullptr) {
    validate(c);
    validate(m);
    validate(cfg);
    check(!book.empty() && book.size() <= 10000, "book must hold 1 to 10000 positions");
    for (const Position& p : book)
        check(std::isfinite(p.strike) && p.strike > 0 && std::isfinite(p.quantity), "bad position");
    const MemoryPlan plan = plan_memory(c, cfg, book.size());      // refuses before allocating anything
    if (plan.total > cfg.memory_budget) over_budget("this book", plan.total, cfg.memory_budget);
    const Paths train_g = simulate(c, m, cfg.train_paths, cfg.seed, cfg.threads, cfg.memory_budget);
    const Paths price_g = simulate(c, m, cfg.price_paths, cfg.seed ^ 0xABCDEF1234567ULL, cfg.threads, cfg.memory_budget);
    const int count = static_cast<int>(book.size());
    const int outer = plan.concurrent;
    cfg.threads = std::max(1, cfg.threads / outer);
    std::vector<Greeks> each(count);
    std::vector<std::vector<double>> values(outer, std::vector<double>(cfg.price_paths));
    std::vector<double> port(cfg.price_paths, 0.0);
    for (int base = 0; base < count; base += outer) {
        const int n = std::min(outer, count - base);
        std::vector<std::exception_ptr> failed(n);
        auto work = [&](int slot) {
            try {
                Contract one = c;
                one.strike = book[base + slot].strike;
                each[base + slot] = price_with_policy(one, m, cfg, train(one, m, cfg, train_g), price_g, &values[slot]);
            } catch (...) { failed[slot] = std::current_exception(); }
        };
        std::vector<std::thread> pool;
        for (int slot = 1; slot < n; ++slot) pool.emplace_back(work, slot);
        work(0);
        for (auto& t : pool) t.join();
        for (const auto& f : failed) if (f) std::rethrow_exception(f);
        for (int slot = 0; slot < n; ++slot)
            for (int p = 0; p < cfg.price_paths; ++p) port[p] += book[base + slot].quantity * values[slot][p];
    }
    Greeks total;
    for (int i = 0; i < count; ++i) {
        total.price += book[i].quantity * each[i].price;
        total.delta += book[i].quantity * each[i].delta;
        total.gamma += book[i].quantity * each[i].gamma;
        // Positions share paths and so are correlated; the sum of |q| x se is an upper bound on the book's sampling error (exact for one position).
        total.delta_stderr += std::fabs(book[i].quantity) * each[i].delta_stderr;
        total.gamma_stderr += std::fabs(book[i].quantity) * each[i].gamma_stderr;
    }
    double sum = 0, sq = 0;              // options share paths, so measure the portfolio itself
    for (int p = 0; p < cfg.price_paths; ++p) { sum += port[p]; sq += port[p] * port[p]; }
    const double mean = sum / cfg.price_paths;
    total.stderr_ = std::sqrt(std::max(sq / cfg.price_paths - mean * mean, 0.0) / cfg.price_paths);
    if (detail) *detail = each;
    return total;
}

inline Greeks mc_price(const Contract& c, const Market& m, const McConfig& cfg) {
    return mc_book(c, m, cfg, {{c.strike, 1}});
}

}  // namespace risk
