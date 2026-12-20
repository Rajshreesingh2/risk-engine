# Real-Time Bermudan Option Risk Engine

Reprices a Bermudan put as UDP market data arrives. A fast delta-gamma path answers while Monte Carlo catches up.

## Quick start (Ubuntu or WSL)

    sudo apt install build-essential cmake
    scripts/demo.sh          # build, test, run with a faulty feed
    scripts/failures.sh      # loss, bursts, stalled worker, kill and restart

## Where each phase lives

| Phase | Files | Try |
| --- | --- | --- |
| 1 Pricer and tree | include/pricer.hpp | `build/price check` |
| 2 Threads, SIMD, checks | include/pricer.hpp, src/price.cpp | `build/price speed`, `converge`, `oos`, `boundary` |
| 3 UDP feed | include/market.hpp, src/sim.cpp | `build/sim --drop 0.05` |
| 4 Queue and fast path | include/spsc.hpp, include/book.hpp, src/engine.cpp | `build/bench_queue` |
| 5 Tuning and failures | scripts/ | `scripts/compare.sh`, `scripts/check_host.sh` |
| 6 Automation | scripts/, .github/workflows/ci.yml | `ctest --test-dir build` |

SIMD build: `cmake -S . -B build-simd -DSIMD=ON && cmake --build build-simd --target price`
Replay a saved stream: `build/engine` in one terminal, `build/sim --replay build/feed.bin` in another.

## Website

A web interface over the real engine. The C++ engine reports its own state as JSON over a Unix socket; a small Python
backend (standard library only) supervises the engine and the market simulator, derives throughput and latency
percentiles, and serves the API and the built site. The browser never sees shared memory.

![Overview](docs/screenshots/desktop-overview.png)

    scripts/run_web.sh          # builds, then serves http://127.0.0.1:8080
    python3 scripts/demo_web.py # scripted session: live risk, a shock, a pricing job, a refused config, a killed engine

Needs Node 20+ only to rebuild the site (`cd web && npm install && npm run build`); `web/dist` is included.
For development run `python3 -m backend` and `cd web && npm run dev` (port 5173, proxies `/api`).

| Page | What it shows |
| --- | --- |
| Overview | Engine status, portfolio value, risk status and why, positions |
| Live market | Spot, volatility and rate history, feed health, simulator controls (shock, loss, pause, cut a feed) |
| Risk analytics | Delta and gamma by position; tree-based sensitivity curves; error of the delta-gamma update by spot move |
| Pricing engine | Run a Bermudan pricing job, compare Monte Carlo variants with the tree, exercise boundary, memory estimate |
| Performance | p50, p99, p99.9 per stage over the last 10 s, latency histogram, throughput |
| Market feed | Sequence numbers, gaps, duplicates, per-feed status, injected faults |
| System health | CPU, memory, worker heartbeats, process log |
| Configuration | Paths, threads, buckets, memory budget, stale-risk limits, book, simulator; engine start, stop, restart |

| | |
| --- | --- |
| ![Risk](docs/screenshots/desktop-risk.png) | ![Pricing](docs/screenshots/desktop-pricing.png) |
| ![Performance](docs/screenshots/desktop-performance.png) | ![Tablet](docs/screenshots/tablet-overview.png) |

More: [market](docs/screenshots/desktop-market.png), [feed](docs/screenshots/desktop-feed.png),
[system](docs/screenshots/desktop-system.png), [configuration](docs/screenshots/desktop-configuration.png),
[engine stopped](docs/screenshots/desktop-engine-stopped.png). A real session is recorded in [docs/demo-session.txt](docs/demo-session.txt).

How it is wired:

    build/sim  --UDP multicast A/B-->  build/engine  --JSON lines, Unix socket-->  backend  --REST + SSE-->  browser
    (stdin: set, jump, pause, feed)     (shm risk slot stays internal)              (supervisor, history)     (React)
    build/price run|sensitivity  <--spawned per request by the backend-->  separate process, JSON on stdout

- **Honesty about data.** Every value on screen comes from the engine, the simulator, or a `price` job. The top bar says
  the feed is simulated. If the engine is stopped, failed or silent the pages say so and show no numbers.
- **Failure handling.** A crashed engine is restarted with backoff (five crashes in a row stop it). An engine that exits
  with code 1 right after start has refused its configuration, so the backend restores the previous one and reports why.
  Pricing jobs run as separate processes with a timeout; one run and one sensitivity job at a time.
- **Latency numbers.** The engine keeps lock-free log histograms (8 buckets per power of two); the backend differences
  two snapshots for a 10 s window, so percentiles are accurate to about 6%. Maximum is since start. Numbers from this
  repository's screenshots were taken on a shared 2-CPU cloud VM and say nothing about real hardware.
- **Security.** Binds to 127.0.0.1 only and has no login. Requests need a localhost `Host` header; changes need a
  JSON content type and a same-origin `Origin`; bodies are limited to 16 KB; every number is range-checked here and again in C++.
- **API.** `GET /api/status`, `/api/stream` (server-sent events), `/api/history`, `/api/logs`, `/api/config`;
  `PUT /api/config`; `POST /api/price`, `/api/sensitivity`, `/api/sim/command`, `/api/engine/{start,stop,restart}`;
  `GET /api/jobs/<id>`. Tests: `python3 -m unittest backend.tests.test_stack -v` (12 tests against the real engine),
  `cd web && npm test`.

## Public deployment, roles and tests

**There is no public URL for this project yet.** It was built where no hosting account or outbound access exists. `docs/DEPLOYMENT.md` gives the exact steps (Docker with Caddy, Render or Fly.io), the required settings and a post-deploy checklist. The Dockerfile has not been built and none of the deploy files has been run against a real host.

- Roles: anyone is a read-only **viewer** (can watch, run bounded pricing jobs, scenarios, and request one repricing); an **admin token** unlocks configuration, engine control, simulator control and logs. The server will not start on a public address without a token and `RISK_ALLOWED_HOSTS`. See `docs/SECURITY.md`.
- Terminal additions: Reprice now, Start/Pause feed, Reset simulation, scenario grid and named stress tests (independent binomial tree), queue depth and high-water mark, last successful repricing time, pricing and market-data versions, stale-risk reasons, repricing-to-published latency, convergence chart for pricing jobs.
- Numerical validation of price and Greeks (bump convergence, standard errors, Black-Scholes check, a finding about the default bump): `docs/VALIDATION.md`.
- API: `docs/API.md`. Benchmark method: `docs/BENCHMARKS.md` and `scripts/benchmark.py` (no performance claims are made from the development VM).
- Tests: `ctest --test-dir build` (C++ incl. thread-cap and worst-case memory tests); `python3 -m unittest backend.tests.test_units backend.tests.test_stack backend.tests.test_security backend.tests.test_transactions backend.tests.test_telemetry backend.tests.test_live_feed`; `cd web && npm test`; browser tests `python3 -m unittest web.e2e.test_browser` (needs `pip install playwright && playwright install chromium` and a built `web/dist`).

## Streamlit version (pricing and validation only)

`streamlit_app.py` runs the pricing, Greeks check, sensitivity and scenario analysis from the real C++ pricer in a Streamlit app. It has no live engine.
See [docs/STREAMLIT.md](docs/STREAMLIT.md).

## Live BTC/ETH prices (optional)

By default the engine is fed by a simulator. `scripts/live_feed.py` feeds it real trades from a public exchange
websocket instead (Binance or Coinbase, no account or key). Details and limits: [docs/LIVE_DATA.md](docs/LIVE_DATA.md).

```bash
python3 -m backend --no-sim --port 8080 &          # backend without the simulator
python3 scripts/live_feed.py --asset btc --rebase 40   # real BTC trades, scaled so the default book (strike 40) is at the money
```

## Memory budget

Every allocation size is computed with checked multiplication and addition (`checked_mul`, `checked_add`,
`matrix_bytes`); an overflow throws `std::overflow_error`. `plan_memory` estimates the whole run (training and pricing
matrices, per-option working sets for the options priced at once, the portfolio accumulator, thread scratch, and an
allowance), and `McConfig::memory_budget` (default 2 GiB, `--memory-mb` on the engine, `memory_mb` in the API) makes
`mc_price`, `mc_book` and `simulate` refuse with `std::length_error` before allocating anything. Memory no longer grows
with the number of positions: options are priced a thread count at a time. Prices are bit-for-bit unchanged (checked
against the previous build at 1, 2 and 3 threads). Tests cover overflow, a 1000-date, 10-million-path request refused in
under 500 ms, exact-budget behaviour, and estimate against measured peak memory (`VmHWM`).

## Advanced features

    scripts/advanced.sh      # option book, two lossy feeds, live monitor

- **A/B feeds:** the same data on two multicast groups; the first copy of each sequence number wins.
- **Option book:** `--book "36:1,40:2,44:-1"` is strike:quantity. Paths are shared across options.
- **Monitor:** `build/monitor` reads risk from shared memory through a seqlock and reports a dead engine.
  It shows "no heartbeat" until the engine starts. Run one engine per machine.

## Sample results (2-CPU cloud VM, not representative of real hardware)

Replace these with your own before quoting any number.

| What | Result |
| --- | --- |
| Price: tree, Monte Carlo | 4.4778, 4.4715 +/- 0.018 (95%) |
| Gamma spread over 20 seeds, 20,000 paths | bump 0.5%: 0.35, 1%: 0.10, 2%: 0.031, 5%: 0.0067 (tree gamma 0.087) |
| Normal equations vs Householder QR (no pivoting) | same price to 6 decimals, about the same time |
| Queue, ring vs mutex | 134 vs 3.9 million/s; round trip p99 1.9 vs 16.5 us |
| Receive batch 32 vs 1, 20,000 msg/s in bursts | kernel-to-user p99 about 3.6-4.3 vs 5.2-10.7 ms (3 runs each) |
| SIMD build (exp loop vectorised, confirmed with -fopt-info-vec) | about 7-8% faster, same price to 6 decimals. `-ffast-math` is off by default and only used for `price` |

## Stale-risk limit

`build/price limits` compares delta-gamma with full repricing over 42 starting points (volatility 0.1, 0.2, 0.4;
rate 2%, 6%; spot 28 to 44). With a tolerance of 0.1% relative error:

- No case exceeded it at a 0.5% move, so the default `--max-move` is 0.5%.
- At 1%, one case did (volatility 0.1, rate 6%, spot 44). That option is cheap (0.127), so a 0.00016 absolute error
  is 0.16% relative. A tolerance in absolute terms might suit cheap options better.
- At 5%, 26 of 42 cases exceeded it. Run it again for your own contract before trusting the limit.
- With the tighter limit, about 5% of published updates are marked unreliable in the normal demo (was about 3%).

## Numerical validation

Run `build/price converge`, `build/price oos`, `build/price boundary` (about 30 s, 3 s and 1 s here).

**Training and pricing paths vary independently** (20 seeds each; error is Monte Carlo minus the tree, 4.4778;
in brackets, seeds whose 95% confidence interval contained the tree price):

| training paths \ pricing paths | 10,000 | 40,000 | 160,000 |
| --- | --- | --- | --- |
| 10,000 | -0.035 (15/20) | -0.042 (4/20) | -0.044 (0/20) |
| 40,000 | -0.008 (19/20) | -0.014 (19/20) | -0.017 (4/20) |
| 160,000 | -0.002 (18/20) | -0.005 (17/20) | -0.007 (19/20) |

More pricing paths narrow the confidence interval but not the error: the exercise policy fitted on too few training
paths is suboptimal, which biases the price low. The interval only measures pricing noise, so with 10,000 training
paths and 160,000 pricing paths it excludes the true value in all 20 seeds. Raise training paths first.

**Out-of-sample regression error** (`oos`): RMSE of the continuation estimate against the cash flow that followed,
on the training paths and on 100,000 fresh ones. They match closely from 10,000 training paths up (for example,
40,000 paths: 1.910 in sample and 1.911 out of sample with 10 buckets), so there is no sign of overfitting there.
Buckets help: 2.18 with one global fit, 1.91 with 10, 1.98 with 50. The bucket count is capped at about one per
100 in-the-money paths, so at 2,000 paths 20 and 50 buckets are the same fit. RMSE is dominated by cash-flow noise,
so it is a blunt measure; the boundary and the price bias are more sensitive.

**Exercise boundary** (`boundary`, plotted by `scripts/plot_boundary.py`, 200,000 training paths):

![exercise boundary](docs/boundary.png)

Averaged over the exercise dates, the 10-bucket boundary is 0.21 away from the tree's (worst 0.84). The single
global fit is 0.77 away (worst 2.09), and sits too low late in the option's life. Early dates are noisy: few paths
reach the boundary, so the fit there is extrapolating and the first date finds no boundary at all.

## What the measurements mean

- `kernel rx -> user space` starts at the kernel's software receive timestamp (SO_TIMESTAMPNS), not the NIC.
  It uses the wall clock, so a clock adjustment during a run would distort it.
- `user rx -> ...` starts after the packet reaches the program.
- Price confidence intervals say nothing about delta or gamma. Use `build/price bump` for those.
- Partitioning instead of sorting in training was measured earlier at about 590 to 425 ms on two threads.

## Design notes

- Packets are full market snapshots, not increments. A lost packet is superseded by the next one, so there is
  no retransmission and no reordering buffer: older or duplicate sequence numbers are dropped and counted.
  Incremental updates would need both.
- Feeds A and B carry identical sequence numbers. First copy wins. `Arbiter` (include/market.hpp) tracks each
  feed separately and is tested without sockets: order, duplicates, gaps, one feed dying, both dying, recovery.
  If both feeds go quiet the engine says so, and risk becomes unreliable once the base result is too old.
- Shared memory: one writer (file lock), many readers, seqlock. The ordering argument and the initialisation
  protocol are written out in `include/shm.hpp`. Tested with threads and with separate processes, including a
  writer killed mid-write with readers alive and a replaced incompatible layout.
  A test cannot prove it, and this VM is x86, which hides some ordering mistakes. Linux only.
- The region is left in /dev/shm. A new engine marks it unreliable until it has priced.
- Regression uses centred and scaled inputs; QR (Householder, no column pivoting) is available through `McConfig::qr`.
- The fast path only adjusts for spot. Time decay, dividends and other factors are not modelled, so a changed
  volatility or rate marks risk unreliable.
- Public pricing functions validate their inputs and throw `std::invalid_argument`.

## Limits and your work

- Linux tuning (core isolation, interrupts, huge pages, perf flame graphs) needs a physical machine.
- Burst overload still drops updates and marks risk unreliable.
- Shutdown waits for a repricing in progress. The fast path publishes every queued tick.
- Every command-line option is range-checked, unknown options are refused, and `tests/cli_test.sh` checks
  about 80 bad inputs (it runs as the `cli` test).
- ARM: the CI runs all tests on x86 and on GitHub's ARM runners (`ubuntu-24.04-arm`), plain and under the
  sanitizers. That workflow has not been run on GitHub yet, and none of this code has run on ARM. The unit tests
  start the engine and use multicast on loopback; that worked on the machine used here but is untested on
  GitHub's runners. Sanitizers cannot prove weak-memory correctness.
- Not done: boundary and error checks for other contracts, a regression-error check near the boundary only,
  pivoted QR.
- Not included: retransmission, NIC hardware timestamps, PRDC or swaption pricing.

Website limits: the backend has no login and refuses to listen beyond localhost; the simulated feed is not market data;
the website, the CI `web` job and ARM runs have not been run on GitHub; screenshot numbers come from a shared 2-CPU VM.
