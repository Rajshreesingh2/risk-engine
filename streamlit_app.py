"""Streamlit version of the Bermudan option risk engine: pricing, validation and scenario analysis.

It compiles and runs the real C++ `price` program from this repository (the same one the website uses). What it does NOT
include is the live part of the project: the UDP multicast feeds, the lock-free queue and the shared-memory publisher.
Those are separate processes that Streamlit's hosting cannot run; see the full repository for them.

Run locally:  streamlit run streamlit_app.py   (needs g++ and cmake; the first start compiles the pricer)
"""
import json
import os
import re
import subprocess
import threading
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent


def pick_build_dir() -> Path:
    """build/ next to this file if that is writable (or already built), otherwise a temporary folder (some hosts mount the repository read-only)."""
    local = ROOT / "build"
    if (local / "price").exists():
        return local
    try:
        local.mkdir(exist_ok=True)
        probe = local / ".write_test"
        probe.write_text("x")
        probe.unlink()
        return local
    except OSError:
        import tempfile
        return Path(tempfile.gettempdir()) / "risk_engine_build"


BUILD = pick_build_dir()
EXE = BUILD / "price"

# Same limits a viewer has on the website (backend/security.py), so a public demo cannot be made to run for ever.
CAPS = {"paths": 200_000, "tree_steps": 5000, "threads": 2, "dates": 120, "buckets": 30, "memory_mb": 512}
JOB_TIMEOUT_S = 150

st.set_page_config(page_title="Bermudan option risk engine", page_icon=None, layout="wide")


# ---- build and run the C++ pricer --------------------------------------------------------------------------------

@st.cache_resource(show_spinner="Compiling the C++ pricer. This happens once after a restart and takes under a minute.")
def ensure_build() -> str:
    if EXE.exists() and os.access(EXE, os.X_OK):
        return str(EXE)
    for cmd in (["cmake", "-S", str(ROOT), "-B", str(BUILD), "-DCMAKE_BUILD_TYPE=Release"],
                ["cmake", "--build", str(BUILD), "--target", "price", "-j", "2"]):
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if p.returncode != 0:
            raise RuntimeError("Build step failed: " + " ".join(cmd[:3]) + "\n" + (p.stderr or p.stdout)[-1500:])
    if not EXE.exists():
        raise RuntimeError("The build finished but build/price does not exist.")
    return str(EXE)


@st.cache_resource
def job_slots() -> threading.Semaphore:
    return threading.Semaphore(2)            # at most two pricing jobs at once across all visitors


class JobError(Exception):
    pass


def call(kind: str, params: dict, extra=()) -> dict:
    exe = ensure_build()
    args = [exe, kind] + [f"{k}={v!r}" if isinstance(v, float) else f"{k}={v}" for k, v in params.items()] + list(extra)
    if not job_slots().acquire(timeout=60):
        raise JobError("The server is busy with other visitors' jobs. Try again in a moment.")
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=JOB_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise JobError(f"The job took longer than {JOB_TIMEOUT_S} seconds and was stopped. Use fewer paths.")
    finally:
        job_slots().release()
    try:
        out = json.loads(p.stdout)
    except ValueError:
        raise JobError((p.stderr or p.stdout or "The pricer produced no output.").strip()[:400])
    if not out.get("ok"):
        raise JobError(out.get("error") or "The pricer refused the request.")
    return out


def run_job(slot: str, kind: str, params: dict, extra=()) -> None:
    try:
        with st.spinner("Running the C++ pricer"):
            st.session_state[slot] = call(kind, params, extra)
            st.session_state[slot + "_error"] = None
    except (JobError, RuntimeError) as e:
        st.session_state[slot + "_error"] = str(e)


def show_error(slot: str) -> None:
    if st.session_state.get(slot + "_error"):
        st.error(st.session_state[slot + "_error"])


# ---- page ---------------------------------------------------------------------------------------------------------

st.title("Bermudan option risk engine")
st.caption("A Bermudan put priced by Longstaff–Schwartz Monte Carlo with bucketed regression, checked against an independent "
           "binomial tree. Every number comes from the C++ program in this repository. The inputs below are values you choose: "
           "this page uses no market data.")

try:
    ensure_build()
except Exception as e:                                                  # show the real reason instead of a blank page
    st.error("The C++ pricer could not be built here.")
    st.code(str(e))
    st.stop()

with st.sidebar:
    st.header("Contract")
    spot = st.number_input("Spot", 0.01, 1e6, 36.0, step=1.0)
    strike = st.number_input("Strike", 0.01, 1e6, 40.0, step=1.0)
    vol = st.number_input("Volatility (annual, fraction)", 0.01, 2.0, 0.20, step=0.01, format="%.2f")
    rate = st.number_input("Risk-free rate (fraction)", -0.5, 0.5, 0.06, step=0.005, format="%.3f")
    maturity = st.number_input("Maturity (years)", 0.05, 30.0, 1.0, step=0.25)
    dates = st.slider("Exercise dates", 1, CAPS["dates"], 50)
    st.divider()
    st.caption("The live engine (UDP feeds, lock-free queue, shared memory, web dashboard) is in the full repository. It cannot run on "
               "this kind of hosting.")

contract = {"spot": float(spot), "vol": float(vol), "rate": float(rate), "strike": float(strike), "maturity": float(maturity), "dates": int(dates)}

tab_price, tab_greeks, tab_sens, tab_scen, tab_about = st.tabs(["Price and convergence", "Greeks check", "Spot sensitivity", "Scenarios", "About"])

# ---- price -----------------------------------------------------------------------------------------------------------
with tab_price:
    c1, c2, c3, c4 = st.columns(4)
    train = c1.number_input("Training paths", 1000, CAPS["paths"], 20_000, step=5000)
    price_paths = c2.number_input("Pricing paths", 1000, CAPS["paths"], 20_000, step=5000)
    buckets = c3.slider("Regression buckets", 1, CAPS["buckets"], 10)
    tree_steps = c4.number_input("Tree steps", 100, CAPS["tree_steps"], 1000, step=100)
    threads = st.slider("Threads", 1, CAPS["threads"], 1)
    if st.button("Run pricing", type="primary", key="run_price"):
        run_job("price", "run", {**contract, "train_paths": int(train), "price_paths": int(price_paths), "buckets": int(buckets),
                                 "threads": int(threads), "tree_steps": int(tree_steps), "seed": 42, "memory_mb": CAPS["memory_mb"]})
    show_error("price")
    res = st.session_state.get("price")
    if res:
        tree = res["tree"]
        m1, m2, m3 = st.columns(3)
        first = res["runs"][0]
        m1.metric("Binomial tree (reference)", f"{tree['price']:.4f}")
        m2.metric("Monte Carlo (first method)", f"{first['price']:.4f}", f"{first['price_error']:+.4f} vs tree", delta_color="off")
        m3.metric("Standard error", f"{first['stderr']:.4f}", f"95% interval ± {first['ci95']:.4f}", delta_color="off")
        st.subheader("Methods compared")
        st.dataframe(pd.DataFrame(res["runs"])[["name", "price", "stderr", "ci95", "price_error", "delta", "gamma", "train_ms", "price_ms", "total_ms"]],
                     hide_index=True, width="stretch")
        conv = pd.DataFrame(res.get("convergence") or [])
        if len(conv) > 1:
            st.subheader("Convergence with the number of pricing paths")
            conv["tree"] = tree["price"]
            st.line_chart(conv.set_index("paths")[["price", "tree"]])
            st.dataframe(conv[["paths", "price", "stderr", "error"]], hide_index=True, width="stretch")
        bnd = res.get("boundary")
        if bnd:
            st.subheader("Early-exercise boundary")
            st.caption("The spot level below which exercising early beats waiting, at each exercise date. Gaps mean no boundary was found at that date.")
            st.line_chart(pd.DataFrame({"time (years)": bnd["time"], "binomial tree": bnd["tree"], "Monte Carlo": bnd["monte_carlo"]}).set_index("time (years)"))
        st.caption(f"Estimated memory {res['memory']['estimate_mb']:.1f} MB of a {CAPS['memory_mb']} MB limit. Timings are for the machine this page runs on, "
                   "shared with other visitors, and are not benchmark claims.")

# ---- greeks ---------------------------------------------------------------------------------------------------------
with tab_greeks:
    st.write("Bump-and-reprice delta and gamma, with Monte Carlo standard errors, for several bump sizes. The one-date contract is a European "
             "put, so it is also compared with the Black–Scholes closed form.")
    g1, g2, g3 = st.columns(3)
    g_paths = g1.number_input("Paths (training and pricing)", 1000, CAPS["paths"], 20_000, step=5000, key="g_paths")
    g_repeats = g2.slider("Repeats with different seeds", 2, 10, 4)
    g_tree = g3.number_input("Tree steps", 100, CAPS["tree_steps"], 1000, step=100, key="g_tree")
    if st.button("Run Greeks check", type="primary", key="run_greeks"):
        run_job("greeks", "greeks", {**contract, "train_paths": int(g_paths), "price_paths": int(g_paths), "buckets": 10, "threads": 1,
                                     "seed": 42, "memory_mb": CAPS["memory_mb"], "tree_steps": int(g_tree), "repeats": int(g_repeats)})
    show_error("greeks")
    gr = st.session_state.get("greeks")
    if gr:
        ref = gr["reference"]
        st.write(f"Tree reference: price {ref['tree']['price']:.4f}, delta {ref['tree']['delta']:.4f}, gamma {ref['tree']['gamma']:.4f}.")
        rows = pd.DataFrame(gr["rows"])
        keep = ["bump_pct", "bump_in_sigma_sqrt_t", "delta", "delta_se", "delta_error_vs_tree", "delta_within_3se",
                "gamma", "gamma_se", "gamma_error_vs_tree", "gamma_within_3se"]
        st.dataframe(rows[[c for c in keep if c in rows.columns]], hide_index=True, width="stretch")
        st.caption("A bump that is too large biases delta; one that is too small makes gamma mostly noise. Compare each error with its standard error.")
        eu = gr.get("european_check")
        if eu:
            st.subheader("Black–Scholes check (one exercise date, European put)")
            st.dataframe(pd.DataFrame([
                {"quantity": "price", "Monte Carlo": eu["mc_price"], "std. error": eu["mc_price_se"], "Black–Scholes": eu["bs_price"], "within 3 SE": eu["price_within_3se"]},
                {"quantity": "delta", "Monte Carlo": eu["mc_delta"], "std. error": eu["mc_delta_se"], "Black–Scholes": eu["bs_delta"], "within 3 SE": eu["delta_within_3se"]},
                {"quantity": "gamma", "Monte Carlo": eu["mc_gamma"], "std. error": eu["mc_gamma_se"], "Black–Scholes": eu["bs_gamma"], "within 3 SE": eu["gamma_within_3se"]},
            ]), hide_index=True, width="stretch")

# ---- sensitivity ----------------------------------------------------------------------------------------------------
with tab_sens:
    st.write("Price, delta and gamma across a range of spot values from the binomial tree, and how well the fast delta-gamma update tracks an exact reprice.")
    s1, s2 = st.columns(2)
    points = s1.slider("Points", 5, 61, 31)
    s_tree = s2.number_input("Tree steps", 100, CAPS["tree_steps"], 1000, step=100, key="s_tree")
    if st.button("Run sensitivity", type="primary", key="run_sens"):
        run_job("sens", "sensitivity", {**contract, "points": int(points), "tree_steps": int(s_tree)})
    show_error("sens")
    se = st.session_state.get("sens")
    if se:
        cv = se["curve"]
        df = pd.DataFrame({"spot": cv["spot"], "tree price": cv["price"], "delta-gamma approximation": cv["approx"]}).set_index("spot")
        st.subheader("Price")
        st.line_chart(df)
        left, right = st.columns(2)
        left.subheader("Delta")
        left.line_chart(pd.DataFrame({"spot": cv["spot"], "delta": cv["delta"]}).set_index("spot"))
        right.subheader("Gamma")
        right.line_chart(pd.DataFrame({"spot": cv["spot"], "gamma": cv["gamma"]}).set_index("spot"))
        st.subheader("Fast update against exact reprice")
        st.dataframe(pd.DataFrame(se["moves"]), hide_index=True, width="stretch")

# ---- scenarios ------------------------------------------------------------------------------------------------------
with tab_scen:
    st.write("Revalues a book on the independent binomial tree at shocked spot and volatility. Profit and loss is against the unshocked tree value.")
    book = st.text_input("Book: strike:quantity, comma separated (negative quantity is short)", "40:1, 36:-2")
    sc_tree = st.number_input("Tree steps", 100, CAPS["tree_steps"], 500, step=100, key="sc_tree")
    if st.button("Run scenarios", type="primary", key="run_scen"):
        parts = [p.strip() for p in book.split(",") if p.strip()]
        ok = 1 <= len(parts) <= 20 and all(re.fullmatch(r"\d+(\.\d+)?:-?\d+(\.\d+)?", p) for p in parts)
        if not ok:
            st.session_state["scen_error"] = "Write the book as strike:quantity pairs, for example 40:1, 36:-2 (at most 20 positions)."
        else:
            run_job("scen", "scenario", {**{k: v for k, v in contract.items() if k != "strike"}, "tree_steps": int(sc_tree)},
                    extra=[f"book={','.join(parts)}"])      # the book carries the strikes
    show_error("scen")
    sc = st.session_state.get("scen")
    if sc:
        st.metric("Book value on the tree", f"{sc['base']['value']:.4f}")
        grid = sc["grid"]
        long = pd.DataFrame([{"spot change %": s, "volatility change (points)": v, "P&L": grid["pnl"][j][i]}
                             for j, v in enumerate(grid["vol_pts"]) for i, s in enumerate(grid["spot_pct"])])
        heat = alt.Chart(long).mark_rect().encode(
            x=alt.X("spot change %:O"), y=alt.Y("volatility change (points):O", sort="descending"),
            color=alt.Color("P&L:Q", scale=alt.Scale(scheme="redblue", domainMid=0)),
            tooltip=["spot change %", "volatility change (points)", alt.Tooltip("P&L:Q", format=".3f")])
        st.altair_chart(heat, width="stretch")
        st.subheader("Stress scenarios")
        st.dataframe(pd.DataFrame([{k: v for k, v in s.items() if k != "by_position"} for s in sc["scenarios"]]), hide_index=True, width="stretch")

# ---- about ----------------------------------------------------------------------------------------------------------
with tab_about:
    st.markdown("""
**What this is.** The pricing and validation part of a real-time Bermudan option risk engine written in C++17. The numbers on this page come from the
same `price` program the engine's website uses.

**What is in the full repository and not here.** UDP multicast market-data feeds with A/B arbitration, a lock-free single-producer queue, a
shared-memory publisher with a seqlock, the continuously repricing engine, the web dashboard with its roles and security checks, sanitizer and
browser tests, and an optional live BTC/ETH price feed.

**Honest limits.**
- Inputs are values you type; no market data is used on this page.
- Timings come from a shared cloud machine and mean nothing about performance on dedicated hardware.
- Results depend on the seed and the number of paths; the standard errors are shown so you can judge them.
- A free hosting instance may go to sleep and take about a minute to wake up.
""")
