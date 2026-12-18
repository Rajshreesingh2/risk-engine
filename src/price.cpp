// Phases 1-2 command line: accuracy, convergence, speed and the stale-limit experiment.
#include <chrono>
#include <cstdio>
#include <map>
#include <set>
#include <cstring>
#include <string>
#include "json.hpp"
#include "market.hpp"
#include "pricer.hpp"
using namespace risk;


// ---- JSON jobs for the web backend: `price run key=value ...` and `price sensitivity key=value ...` ----
namespace {

struct Params {
    std::map<std::string, std::string> kv;
    std::set<std::string> used;
    Params(int argc, char** argv) {
        for (int i = 2; i < argc; ++i) {
            const std::string t = argv[i];
            const size_t eq = t.find('=');
            if (eq == std::string::npos || eq == 0) throw std::invalid_argument("expected key=value, got '" + t + "'");
            if (!kv.emplace(t.substr(0, eq), t.substr(eq + 1)).second) throw std::invalid_argument("duplicate parameter '" + t.substr(0, eq) + "'");
        }
    }
    double get(const std::string& k, double def, double lo, double hi, bool integer = false) {
        used.insert(k);
        const auto it = kv.find(k);
        if (it == kv.end()) return def;
        char* end = nullptr;
        const double v = strtod(it->second.c_str(), &end);
        if (it->second.empty() || *end != 0 || !std::isfinite(v) || v < lo || v > hi || (integer && v != std::floor(v))) {
            char text[160];
            snprintf(text, sizeof text, "%s must be %sbetween %g and %g", k.c_str(), integer ? "a whole number " : "", lo, hi);
            throw std::invalid_argument(text);
        }
        return v;
    }
    std::string text(const std::string& k, const std::string& def) {
        used.insert(k);
        const auto it = kv.find(k);
        return it == kv.end() ? def : it->second;
    }
    void finish() const {
        for (const auto& e : kv) if (!used.count(e.first)) throw std::invalid_argument("unknown parameter '" + e.first + "'");
    }
};

double ms_since(std::chrono::steady_clock::time_point t) {
    return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t).count();
}

void write_market(Json& j, const Contract& c, const Market& m) {
    j.key("input").begin_object().kv("spot", m.spot).kv("vol", m.vol).kv("rate", m.rate).kv("strike", c.strike)
        .kv("maturity", c.maturity).kvi("dates", c.dates).end_object();
}

int pricing_run(Params& a) {
    Contract c;
    Market m;
    m.spot = a.get("spot", 36, 0.01, 1e6);
    m.vol = a.get("vol", 0.2, 0.01, 2);
    m.rate = a.get("rate", 0.06, -0.5, 0.5);
    c.strike = a.get("strike", 40, 0.01, 1e6);
    c.maturity = a.get("maturity", 1, 0.05, 30);
    c.dates = static_cast<int>(a.get("dates", 50, 1, 400, true));
    McConfig cfg;
    cfg.train_paths = static_cast<int>(a.get("train_paths", 100000, 1000, 10000000, true));
    cfg.price_paths = static_cast<int>(a.get("price_paths", 100000, 1000, 10000000, true));
    cfg.buckets = static_cast<int>(a.get("buckets", 10, 1, 100, true));
    cfg.threads = static_cast<int>(a.get("threads", std::max(1u, std::thread::hardware_concurrency()), 1, 256, true));
    cfg.seed = static_cast<uint64_t>(a.get("seed", 42, 0, 9e15, true));
    cfg.bump = a.get("bump", 0.05, 0.001, 0.5);
    const int tree_steps = static_cast<int>(a.get("tree_steps", 5000, 100, 20000, true));
    cfg.memory_budget = static_cast<size_t>(a.get("memory_mb", 2048, 16, 65536, true)) * kMiB;
    a.finish();

    const MemoryPlan plan = plan_memory(c, cfg, 1);
    if (plan.total > cfg.memory_budget) over_budget("this pricing run", plan.total, cfg.memory_budget);

    auto t = std::chrono::steady_clock::now();
    const Greeks tree = tree_price(c, m, tree_steps);
    const double tree_ms = ms_since(t);
    t = std::chrono::steady_clock::now();
    const Paths train_paths = simulate(c, m, cfg.train_paths, cfg.seed, cfg.threads, cfg.memory_budget);
    const Paths price_paths = simulate(c, m, cfg.price_paths, cfg.seed ^ 0xABCDEF1234567ULL, cfg.threads, cfg.memory_budget);
    const double sim_ms = ms_since(t);

    struct Variant { const char* name; int buckets; bool qr; };
    std::vector<Variant> variants = {{"Bucketed regression", cfg.buckets, false}};
    if (cfg.buckets > 1) variants.push_back({"One global polynomial", 1, false});
    variants.push_back({"Bucketed, QR solver", cfg.buckets, true});

    Json j;
    j.begin_object().kvb("ok", true).kvs("kind", "pricing_run");
    write_market(j, c, m);
    j.key("config").begin_object().kvi("train_paths", cfg.train_paths).kvi("price_paths", cfg.price_paths)
        .kvi("buckets", cfg.buckets).kvi("threads", cfg.threads).kvi("seed", static_cast<long long>(cfg.seed))
        .kv("bump", cfg.bump).kvi("tree_steps", tree_steps).end_object();
    j.key("tree").begin_object().kv("price", tree.price).kv("delta", tree.delta).kv("gamma", tree.gamma)
        .kvi("steps", std::max(1, tree_steps / c.dates) * c.dates).kv("ms", tree_ms).end_object();
    j.kv("simulate_ms", sim_ms);
    j.key("runs").begin_array();
    std::vector<double> mc_boundary;
    for (size_t v = 0; v < variants.size(); ++v) {
        McConfig k = cfg;
        k.buckets = variants[v].buckets;
        k.qr = variants[v].qr;
        t = std::chrono::steady_clock::now();
        const Policy policy = train(c, m, k, train_paths);
        const double train_ms = ms_since(t);
        t = std::chrono::steady_clock::now();
        const Greeks g = price_with_policy(c, m, k, policy, price_paths);
        const double price_ms = ms_since(t);
        if (v == 0) mc_boundary = policy_boundary(c, policy);
        j.begin_object().kvs("name", variants[v].name).kvi("buckets", k.buckets).kvb("qr", k.qr)
            .kv("price", g.price).kv("delta", g.delta).kv("gamma", g.gamma).kv("stderr", g.stderr_)
            .kv("ci95", 1.96 * g.stderr_).kv("price_error", g.price - tree.price)
            .kv("delta_error", g.delta - tree.delta).kv("gamma_error", g.gamma - tree.gamma)
            .kv("train_ms", train_ms).kv("price_ms", price_ms).kv("total_ms", train_ms + price_ms).end_object();
    }
    j.end_array();
    // Convergence: the first variant's policy priced on growing prefixes of the same fresh paths (running estimates, so
    // successive points share samples). The standard error should fall like 1/sqrt(paths); the error against the tree
    // stops falling where the fitted exercise rule, not the sampling, limits accuracy.
    j.key("convergence").begin_array();
    {
        McConfig k = cfg;
        k.buckets = variants[0].buckets;
        k.qr = variants[0].qr;
        const Policy policy = train(c, m, k, train_paths);
        for (int div : {16, 8, 4, 2, 1}) {
            const int n = std::max(1000, cfg.price_paths / div);
            if (n > cfg.price_paths) continue;
            Paths prefix(price_paths.size());
            for (size_t d = 0; d < price_paths.size(); ++d) prefix[d].assign(price_paths[d].begin(), price_paths[d].begin() + n);
            k.price_paths = n;
            const Greeks g = price_with_policy(c, m, k, policy, prefix);
            j.begin_object().kvi("paths", n).kv("price", g.price).kv("stderr", g.stderr_).kv("ci95", 1.96 * g.stderr_)
                .kv("error", g.price - tree.price).end_object();
        }
    }
    j.end_array();
    const std::vector<double> tree_bound = tree_boundary(c, m, std::min(tree_steps, 5000));
    j.key("boundary").begin_object().key("time").begin_array();
    for (int d = 0; d + 1 < c.dates; ++d) j.num(c.maturity * (d + 1) / c.dates);
    j.end_array().key("tree").begin_array();
    for (int d = 0; d + 1 < c.dates; ++d) j.num(tree_bound[d] > 0 ? tree_bound[d] : std::nan(""));
    j.end_array().key("monte_carlo").begin_array();
    for (int d = 0; d + 1 < c.dates; ++d) j.num(mc_boundary[d] > 0 ? mc_boundary[d] : std::nan(""));
    j.end_array().end_object();
    j.key("memory").begin_object().kv("estimate_mb", plan.total / double(kMiB)).kv("budget_mb", cfg.memory_budget / double(kMiB))
        .kv("train_matrix_mb", plan.train_matrix / double(kMiB)).kv("price_matrix_mb", plan.price_matrix / double(kMiB)).end_object();
    j.kvi("hardware_threads", std::thread::hardware_concurrency());
    j.end_object();
    puts(j.text().c_str());
    return 0;
}

int sensitivity(Params& a) {
    Contract c;
    Market m;
    m.spot = a.get("spot", 36, 0.01, 1e6);
    m.vol = a.get("vol", 0.2, 0.01, 2);
    m.rate = a.get("rate", 0.06, -0.5, 0.5);
    c.strike = a.get("strike", 40, 0.01, 1e6);
    c.maturity = a.get("maturity", 1, 0.05, 30);
    c.dates = static_cast<int>(a.get("dates", 50, 1, 400, true));
    const int points = static_cast<int>(a.get("points", 41, 5, 101, true));
    const double span = a.get("span", 0.25, 0.02, 0.5);
    const int steps = static_cast<int>(a.get("tree_steps", 2000, 100, 5000, true));
    a.finish();
    const auto t0 = std::chrono::steady_clock::now();
    const Greeks base = tree_price(c, m, steps);
    Json j;
    j.begin_object().kvb("ok", true).kvs("kind", "sensitivity");
    write_market(j, c, m);
    j.key("base").begin_object().kv("price", base.price).kv("delta", base.delta).kv("gamma", base.gamma).end_object();
    std::vector<double> spots, price, delta, gamma, approx;
    for (int k = 0; k < points; ++k) {
        Market x = m;
        x.spot = m.spot * (1 - span + 2 * span * k / (points - 1));
        const Greeks g = tree_price(c, x, steps);
        const double dS = x.spot - m.spot;
        spots.push_back(x.spot); price.push_back(g.price); delta.push_back(g.delta); gamma.push_back(g.gamma);
        approx.push_back(base.price + base.delta * dS + 0.5 * base.gamma * dS * dS);
    }
    auto series = [&](const char* name, const std::vector<double>& v) {
        j.key(name).begin_array();
        for (double x : v) j.num(x);
        j.end_array();
    };
    j.key("curve").begin_object();
    series("spot", spots); series("price", price); series("delta", delta); series("gamma", gamma); series("approx", approx);
    j.end_object();
    j.key("moves").begin_array();
    for (double pct : {-5.0, -2.0, -1.0, -0.5, -0.25, -0.1, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0}) {
        Market x = m;
        x.spot = m.spot * (1 + pct / 100);
        const double dS = x.spot - m.spot, full = tree_price(c, x, steps).price;
        const double ap = base.price + base.delta * dS + 0.5 * base.gamma * dS * dS;
        j.begin_object().kv("pct", pct).kv("spot", x.spot).kv("full", full).kv("approx", ap)
            .kv("abs_error", std::fabs(full - ap)).kv("rel_error", std::fabs(full - ap) / std::max(std::fabs(full), 1e-9)).end_object();
    }
    j.end_array().kv("ms", ms_since(t0)).end_object();
    puts(j.text().c_str());
    return 0;
}

// "36:1,40:2" -> positions. Strict: every item needs a positive strike and a non-zero quantity.
std::vector<Position> parse_positions(const std::string& text) {
    if (text.empty() || text.size() > 2000) throw std::invalid_argument("book must be 1 to 2000 characters");
    std::vector<Position> out;
    for (size_t at = 0; at <= text.size();) {
        size_t end = text.find(',', at);
        if (end == std::string::npos) end = text.size();
        const std::string item = text.substr(at, end - at);
        const size_t colon = item.find(':');
        char* e1 = nullptr;
        char* e2 = nullptr;
        const double strike = strtod(item.c_str(), &e1);
        const double qty = colon == std::string::npos ? 1 : strtod(item.c_str() + colon + 1, &e2);
        const bool shape = !item.empty() && (colon == std::string::npos ? *e1 == 0 : (e1 == item.c_str() + colon && *e2 == 0));
        if (!shape || !std::isfinite(strike) || strike <= 0 || strike > 1e6 || !std::isfinite(qty) || qty == 0 || std::fabs(qty) > 1e6)
            throw std::invalid_argument("bad book entry '" + item + "' (use strike:quantity, strike above 0, quantity not 0)");
        out.push_back({strike, qty});
        if (out.size() > 50) throw std::invalid_argument("book has more than 50 positions");
        at = end + 1;
    }
    return out;
}

// Revalues the book (binomial tree, so independent of the Monte Carlo engine) under spot / volatility / rate shocks.
int scenario(Params& a) {
    Contract c;
    Market m;
    m.spot = a.get("spot", 36, 0.01, 1e6);
    m.vol = a.get("vol", 0.2, 0.01, 2);
    m.rate = a.get("rate", 0.06, -0.5, 0.5);
    c.maturity = a.get("maturity", 1, 0.05, 30);
    c.dates = static_cast<int>(a.get("dates", 50, 1, 400, true));
    const int steps = static_cast<int>(a.get("tree_steps", 1000, 100, 3000, true));
    const std::vector<Position> book = parse_positions(a.text("book", "40:1"));
    a.finish();
    const auto t0 = std::chrono::steady_clock::now();
    auto value_of = [&](double spot_pct, double vol_pts, double rate_bp, std::vector<double>* parts) -> double {
        Market x = m;
        x.spot = m.spot * (1 + spot_pct / 100);
        x.vol = m.vol + vol_pts / 100;
        x.rate = m.rate + rate_bp / 1e4;
        if (!(x.spot > 0) || x.vol < 0.01 || x.vol > 2 || std::fabs(x.rate) >= 0.5) return std::nan("");
        double total = 0;
        for (const Position& p : book) {
            Contract k = c;
            k.strike = p.strike;
            const double v = p.quantity * tree_price(k, x, steps).price;
            if (parts) parts->push_back(v);
            total += v;
        }
        return total;
    };
    std::vector<double> base_parts;
    const double base = value_of(0, 0, 0, &base_parts);
    Json j;
    j.begin_object().kvb("ok", true).kvs("kind", "scenario");
    write_market(j, c, m);
    j.key("base").begin_object().kv("value", base).key("positions").begin_array();
    for (size_t i = 0; i < book.size(); ++i) j.begin_object().kv("strike", book[i].strike).kv("quantity", book[i].quantity).kv("value", base_parts[i]).end_object();
    j.end_array().end_object();
    const double spot_axis[] = {-20, -15, -10, -5, 0, 5, 10, 15, 20}, vol_axis[] = {-5, 0, 5, 10, 15};
    j.key("grid").begin_object().key("spot_pct").begin_array();
    for (double x : spot_axis) j.num(x);
    j.end_array().key("vol_pts").begin_array();
    for (double v : vol_axis) j.num(v);
    j.end_array().key("pnl").begin_array();
    for (double v : vol_axis) {
        j.begin_array();
        for (double x : spot_axis) j.num(value_of(x, v, 0, nullptr) - base);
        j.end_array();
    }
    j.end_array().end_object();
    struct Named { const char* name; double spot_pct, vol_pts, rate_bp; };
    const Named named[] = {{"Equity crash: spot \u221220%, volatility +15 points", -20, 15, 0},
                           {"Sell-off: spot \u221210%, volatility +8 points", -10, 8, 0},
                           {"Rally: spot +10%, volatility \u22124 points", 10, -4, 0},
                           {"Volatility spike: +10 points", 0, 10, 0},
                           {"Volatility collapse: \u22125 points", 0, -5, 0},
                           {"Rates up 100 bp", 0, 0, 100},
                           {"Rates down 100 bp", 0, 0, -100}};
    j.key("scenarios").begin_array();
    for (const Named& n : named) {
        std::vector<double> parts;
        const double v = value_of(n.spot_pct, n.vol_pts, n.rate_bp, &parts);
        j.begin_object().kvs("name", n.name).kv("spot_pct", n.spot_pct).kv("vol_pts", n.vol_pts).kv("rate_bp", n.rate_bp).kv("pnl", v - base);
        j.key("by_position").begin_array();
        for (size_t i = 0; i < parts.size(); ++i) j.num(parts[i] - base_parts[i]);
        j.end_array().end_object();
    }
    j.end_array().kvi("tree_steps", steps).kv("ms", ms_since(t0)).end_object();
    puts(j.text().c_str());
    return 0;
}


// Black-Scholes European put, the analytic reference when there is a single exercise date.
struct BsPut { double price, delta, gamma; };
BsPut black_scholes_put(const Contract& c, const Market& m) {
    const double T = c.maturity, K = c.strike, S = m.spot, sd = m.vol * std::sqrt(T);
    const double d1 = (std::log(S / K) + (m.rate + 0.5 * m.vol * m.vol) * T) / sd, d2 = d1 - sd;
    auto N = [](double x) { return 0.5 * std::erfc(-x / std::sqrt(2.0)); };
    const double n1 = std::exp(-0.5 * d1 * d1) / std::sqrt(2 * M_PI);
    return {K * std::exp(-m.rate * T) * N(-d2) - S * N(-d1), N(d1) - 1, n1 / (S * sd)};
}

// Do the finite-difference Greeks deserve trust? For several bump sizes: the Greeks, their sampling error from the paths themselves
// (pathwise common-random-number estimates), their spread across independent seeds, and the error against the tree and, where it
// applies, the analytic European answer. An estimate "agrees" when it lies within three combined standard errors of the reference.
int greeks_job(Params& a) {
    Contract c;
    Market m;
    McConfig cfg;
    m.spot = a.get("spot", 36, 0.01, 1e6);
    m.vol = a.get("vol", 0.2, 0.01, 2);
    m.rate = a.get("rate", 0.06, -0.5, 0.5);
    c.strike = a.get("strike", 40, 0.01, 1e6);
    c.maturity = a.get("maturity", 1, 0.05, 30);
    c.dates = static_cast<int>(a.get("dates", 50, 1, 400, true));
    cfg.train_paths = static_cast<int>(a.get("train_paths", 50000, 1000, 2000000, true));
    cfg.price_paths = static_cast<int>(a.get("price_paths", 50000, 1000, 2000000, true));
    cfg.buckets = static_cast<int>(a.get("buckets", 10, 1, 100, true));
    cfg.threads = static_cast<int>(a.get("threads", 1, 1, 64, true));
    cfg.seed = static_cast<uint64_t>(a.get("seed", 42, 0, 9e15, true));
    cfg.memory_budget = static_cast<size_t>(a.get("memory_mb", 2048, 16, 65536, true)) * kMiB;
    const int steps = static_cast<int>(a.get("tree_steps", 2000, 100, 20000, true));
    const int repeats = static_cast<int>(a.get("repeats", 6, 2, 40, true));
    a.finish();
    validate(c); validate(m); validate(cfg);
    const auto t0 = std::chrono::steady_clock::now();
    const Greeks tree = tree_price(c, m, steps);
    Contract one = c; one.dates = 1;
    const BsPut bs = black_scholes_put(c, m);
    Json j;
    j.begin_object().kvb("ok", true).kvs("kind", "greeks");
    write_market(j, c, m);
    j.key("reference").begin_object().key("tree").begin_object().kv("price", tree.price).kv("delta", tree.delta).kv("gamma", tree.gamma).kvi("steps", steps).end_object();
    j.key("black_scholes_european").begin_object().kv("price", bs.price).kv("delta", bs.delta).kv("gamma", bs.gamma).kvb("applies_to_this_contract", c.dates == 1).end_object().end_object();
    j.key("rows").begin_array();
    for (double h : {0.0025, 0.005, 0.01, 0.02, 0.05}) {
        cfg.bump = h;
        const Greeks g = mc_price(c, m, cfg);
        double d = 0, dd = 0, gm = 0, gg = 0;
        McConfig k = cfg;
        for (int r = 0; r < repeats; ++r) {
            k.seed = cfg.seed + 1000 + r;
            const Greeks x = mc_price(c, m, k);
            d += x.delta; dd += x.delta * x.delta; gm += x.gamma; gg += x.gamma * x.gamma;
        }
        auto sd = [&](double s, double sq) { return std::sqrt(std::max(sq - s * s / repeats, 0.0) / (repeats - 1)); };
        const double derr = g.delta - tree.delta, gerr = g.gamma - tree.gamma;
        j.begin_object().kv("bump_pct", 100 * h).kv("bump_in_sigma_sqrt_t", h * m.spot / (m.spot * m.vol * std::sqrt(c.maturity))).kv("price", g.price).kv("delta", g.delta).kv("delta_se", g.delta_stderr).kv("gamma", g.gamma).kv("gamma_se", g.gamma_stderr)
            .kv("delta_seed_sd", sd(d, dd)).kv("gamma_seed_sd", sd(gm, gg)).kv("delta_mean_over_seeds", d / repeats).kv("gamma_mean_over_seeds", gm / repeats)
            .kv("delta_error_vs_tree", derr).kv("gamma_error_vs_tree", gerr)
            .kvb("delta_within_3se", std::fabs(derr) <= 3 * g.delta_stderr).kvb("gamma_within_3se", std::fabs(gerr) <= 3 * g.gamma_stderr).end_object();
    }
    j.end_array();
    // The same engine on a one-date contract must reproduce Black-Scholes: this checks the simulator, discounting and Greeks code
    // without any exercise-policy approximation.
    cfg.bump = 0.01;
    const Greeks e = mc_price(one, m, cfg);
    const BsPut b1 = black_scholes_put(one, m);
    j.key("european_check").begin_object().kv("bump_pct", 1.0).kv("mc_price", e.price).kv("mc_price_se", e.stderr_).kv("bs_price", b1.price)
        .kv("mc_delta", e.delta).kv("mc_delta_se", e.delta_stderr).kv("bs_delta", b1.delta).kv("mc_gamma", e.gamma).kv("mc_gamma_se", e.gamma_stderr).kv("bs_gamma", b1.gamma)
        .kvb("price_within_3se", std::fabs(e.price - b1.price) <= 3 * e.stderr_).kvb("delta_within_3se", std::fabs(e.delta - b1.delta) <= 3 * e.delta_stderr)
        .kvb("gamma_within_3se", std::fabs(e.gamma - b1.gamma) <= 3 * e.gamma_stderr).end_object();
    j.kvi("repeats", repeats).kvi("price_paths", cfg.price_paths).kv("ms", ms_since(t0)).end_object();
    puts(j.text().c_str());
    return 0;
}

int json_job(const std::string& mode, int argc, char** argv) {
    try {
        Params a(argc, argv);
        return mode == "run" ? pricing_run(a) : mode == "scenario" ? scenario(a) : mode == "greeks" ? greeks_job(a) : sensitivity(a);
    } catch (const std::exception& e) {
        const bool input = dynamic_cast<const std::invalid_argument*>(&e) != nullptr;
        const bool budget = dynamic_cast<const std::length_error*>(&e) || dynamic_cast<const std::overflow_error*>(&e);
        Json j;
        j.begin_object().kvb("ok", false).kvs("kind", input ? "invalid_input" : budget ? "memory_budget" : "internal")
            .kvs("error", e.what()).end_object();
        puts(j.text().c_str());
        return 1;
    }
}

}  // namespace

int main(int argc, char** argv) {
    const std::string mode = argc > 1 ? argv[1] : "check";
    if (mode == "run" || mode == "sensitivity" || mode == "scenario" || mode == "greeks") return json_job(mode, argc, argv);
    const Contract c;
    const Market m;
    McConfig cfg;
    cfg.threads = static_cast<int>(std::max(1u, std::thread::hardware_concurrency()));
    if (mode == "check") {
        const Greeks t = tree_price(c, m, 20000);
        printf("%-22s price %.5f  delta %.4f  gamma %.4f\n", "binomial tree", t.price, t.delta, t.gamma);
        for (int buckets : {10, 1}) {
            cfg.buckets = buckets;
            const Greeks g = mc_price(c, m, cfg);
            printf("%-22s price %.5f  delta %.4f  gamma %.4f  (95%% CI +/- %.4f)\n",
                   buckets > 1 ? "MC, 10 buckets" : "MC, one global fit", g.price, g.delta, g.gamma,
                   1.96 * g.stderr_);
        }
    } else if (mode == "converge") {
        // Training and pricing path counts vary independently; 20 seeds each.
        const double ref = tree_price(c, m, 20000).price;
        const int seeds = 20;
        const int counts[3] = {10000, 40000, 160000};
        printf("tree reference %.5f\n", ref);
        printf("train_paths,price_paths,mean_error,sd_price,mean_stderr,seeds_where_95pct_CI_covers_tree\n");
        struct Acc { double err = 0, sum = 0, sq = 0, se = 0; int cover = 0; } acc[3][3];
        for (int seed = 1; seed <= seeds; ++seed)
            for (int ti = 0; ti < 3; ++ti) {
                cfg.train_paths = counts[ti];
                cfg.seed = seed;
                const Policy pol = train(c, m, cfg, simulate(c, m, counts[ti], seed, cfg.threads));
                for (int pi = 0; pi < 3; ++pi) {
                    cfg.price_paths = counts[pi];
                    const Greeks r = price_with_policy(c, m, cfg, pol,
                        simulate(c, m, counts[pi], seed ^ 0xABCDEF1234567ULL, cfg.threads));
                    Acc& a = acc[ti][pi];
                    a.err += r.price - ref; a.sum += r.price; a.sq += r.price * r.price; a.se += r.stderr_;
                    a.cover += std::fabs(r.price - ref) <= 1.96 * r.stderr_;
                }
            }
        for (int ti = 0; ti < 3; ++ti)
            for (int pi = 0; pi < 3; ++pi) {
                const Acc& a = acc[ti][pi];
                printf("%d,%d,%+.4f,%.4f,%.4f,%d of %d\n", counts[ti], counts[pi], a.err / seeds,
                       std::sqrt(std::max(a.sq - a.sum * a.sum / seeds, 0.0) / (seeds - 1)), a.se / seeds,
                       a.cover, seeds);
            }
    } else if (mode == "oos") {
        // In-sample against out-of-sample regression error, by training paths and bucket count.
        printf("train_paths,buckets,in_sample_rmse,out_of_sample_rmse,price\n");
        const Paths fresh = simulate(c, m, 100000, 999, cfg.threads);
        for (int paths : {2000, 10000, 40000, 160000})
            for (int buckets : {1, 5, 10, 20, 50}) {
                cfg.train_paths = paths;
                cfg.buckets = buckets;
                cfg.seed = 5;
                const Paths tr = simulate(c, m, paths, cfg.seed, cfg.threads);
                const Policy pol = train(c, m, cfg, tr);
                cfg.price_paths = 100000;
                printf("%d,%d,%.4f,%.4f,%.4f\n", paths, buckets, regression_rmse(c, m, pol, tr),
                       regression_rmse(c, m, pol, fresh), price_with_policy(c, m, cfg, pol, fresh).price);
            }
    } else if (mode == "boundary") {
        // CSV for scripts/plot_boundary.py: exercise boundary from the tree and from two fitted policies.
        cfg.train_paths = 200000;
        const std::vector<double> tree = tree_boundary(c, m, 5000);
        cfg.buckets = 10;
        const std::vector<double> mc = policy_boundary(c, train(c, m, cfg, simulate(c, m, cfg.train_paths, cfg.seed, cfg.threads)));
        cfg.buckets = 1;
        const std::vector<double> global = policy_boundary(c, train(c, m, cfg, simulate(c, m, cfg.train_paths, cfg.seed, cfg.threads)));
        printf("time,tree,mc_10_buckets,mc_global_fit\n");
        for (int d = 0; d < c.dates; ++d)
            printf("%.2f,%.4f,%.4f,%.4f\n", c.maturity * (d + 1) / c.dates, tree[d], mc[d], global[d]);
    } else if (mode == "speed") {
        const int max = cfg.threads;
        printf("threads,milliseconds,price\n");
        for (int th = 1; th <= max; th *= 2) {
            cfg.threads = th;
            const int64_t a = now_ns();
            const Greeks g = mc_price(c, m, cfg);
            printf("%d,%.1f,%.5f\n", th, (now_ns() - a) / 1e6, g.price);
        }
    } else if (mode == "bump") {
        // Mean and spread of the Greeks over 20 seeds, against the tree.
        const Greeks t = tree_price(c, m, 10000);
        printf("tree delta %.4f gamma %.4f\nbump_pct,delta,delta_sd,gamma,gamma_sd\n", t.delta, t.gamma);
        cfg.train_paths = cfg.price_paths = 20000;
        for (double h : {0.001, 0.0025, 0.005, 0.01, 0.02, 0.05}) {
            double d = 0, dd = 0, g = 0, gg = 0;
            const int runs = 20;
            for (int seed = 1; seed <= runs; ++seed) {
                cfg.seed = seed;
                cfg.bump = h;
                const Greeks r = mc_price(c, m, cfg);
                d += r.delta; dd += r.delta * r.delta; g += r.gamma; gg += r.gamma * r.gamma;
            }
            auto sd = [&](double s, double sq) { return std::sqrt(std::max(sq - s * s / runs, 0.0) / (runs - 1)); };
            printf("%.2f,%.4f,%.4f,%.4f,%.4f\n", 100 * h, d / runs, sd(d, dd), g / runs, sd(g, gg));
        }
    } else if (mode == "solver") {
        for (bool qr : {false, true}) {
            cfg.qr = qr;
            const int64_t a = now_ns();
            const Greeks g = mc_price(c, m, cfg);
            printf("%-18s price %.6f delta %.5f  %.0f ms\n", qr ? "Householder QR" : "normal equations",
                   g.price, g.delta, (now_ns() - a) / 1e6);
        }
    } else if (mode == "limits") {
        // Smallest spot move (either direction) where delta-gamma misses full repricing by more than
        // the tolerance, for several volatilities, rates and starting spots.
        const double tol = 1e-3;
        printf("tolerance %.0e relative\nvol,rate,spot,first_move_over_tolerance_pct\n", tol);
        double worst = 1e9;
        for (double vol : {0.1, 0.2, 0.4})
            for (double rate : {0.02, 0.06})
                for (double s0 : {28.0, 32.0, 34.0, 36.0, 38.0, 40.0, 44.0}) {
                    Market base{s0, vol, rate};
                    const Greeks b = tree_price(c, base, 2000);
                    double first = 0;
                    for (double mv : {0.1, 0.25, 0.5, 1.0, 2.0, 5.0}) {
                        for (double sign : {-1.0, 1.0}) {
                            Market x = base;
                            x.spot = s0 * (1 + sign * mv / 100);
                            const double dS = x.spot - s0, full = tree_price(c, x, 2000).price;
                            const double approx = b.price + b.delta * dS + 0.5 * b.gamma * dS * dS;
                            if (!first && std::fabs(full - approx) / std::max(std::fabs(full), 1e-9) > tol) first = mv;
                        }
                    }
                    if (first) worst = std::min(worst, first);
                    if (first) printf("%.2f,%.2f,%.0f,%.2f\n", vol, rate, s0, first);
                    else printf("%.2f,%.2f,%.0f,none up to 5\n", vol, rate, s0);
                }
        printf("smallest move over tolerance in any case: %s%.2f%%\n", worst < 1e8 ? "" : "none, ", worst < 1e8 ? worst : 5.0);
    } else if (mode == "stale") {
        // Error of delta-gamma against full repricing (tree), away from and near exercise.
        printf("base_spot,move_pct,full,approx,rel_error\n");
        for (double s0 : {36.0, 33.0}) {
            Market base = m;
            base.spot = s0;
            const Greeks b = tree_price(c, base, 10000);
            for (double mv : {-5.0, -2.0, -1.0, -0.5, -0.25, -0.1, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0}) {
                Market x = base;
                x.spot = s0 * (1 + mv / 100);
                const double dS = x.spot - s0, full = tree_price(c, x, 10000).price;
                const double approx = b.price + b.delta * dS + 0.5 * b.gamma * dS * dS;
                printf("%.0f,%.2f,%.5f,%.5f,%.2e\n", s0, mv, full, approx,
                       std::fabs(full - approx) / std::max(std::fabs(full), 1e-9));
            }
        }
    } else {
        printf("usage: price [check|converge|oos|boundary|speed|stale|limits|bump|solver|run|sensitivity|scenario|greeks]\n");
        return 1;
    }
}
