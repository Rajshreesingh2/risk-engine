# Benchmark methodology

This document describes how to measure. It contains **no performance claims**, because this repository was developed in a shared 2-vCPU cloud VM, where timings are real for that VM and say nothing about bare-metal HFT hardware. Do not quote numbers from it. Measure on your own machine and publish those.

## What is measured
1. **Pricing throughput and determinism** (`scripts/benchmark.py`): wall time of `build/price run` for 1 and 2 threads, after warm-up, repeated runs, median and range, plus a check that the price is bit-identical on every run and across thread counts.
2. **Engine latency distributions** (live): the engine reports log-histograms for kernel-to-process, receiver handling, update-to-published-risk (fast path), full repricing and repricing-to-published. The Performance page shows p50, p99, p99.9 and max over a 10-second window. Percentiles are bucket midpoints (bucket width at most 12.5%, so roughly 6% error); the maximum is exact since start.
3. **Queue behaviour**: tick queue depth, high-water mark, dropped and skipped updates (System health page).
4. **Memory**: `ctest -R mem_worst` compares the itemised pre-run estimate with measured peak RSS (VmHWM) in fresh processes for normal-equation and QR paths.

## Procedure
1. Use a physical Linux machine you control. Note CPU model, core count, kernel, governor, whether SMT is on, and whether it is virtualised (the script records these).
2. Build in Release: `cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j`.
3. Set the performance governor, close other programs, and for latency runs pin threads and isolate cores as described in the Linux tuning section of the README.
4. `python3 scripts/benchmark.py --runs 15 --warmup 3 --paths 100000 --threads 1,2,4 --out docs/benchmark-results.json`.
5. Start the stack (`scripts/run_web.sh`), let it run at least 10 minutes at a fixed tick rate, then record the Performance page values and the engine's final report on shutdown. Repeat on three separate days or boots before quoting a figure.
6. Report medians with ranges, the exact commit, and the hardware description. State clearly when a figure comes from a virtual machine.

## Caveats
- Timer and scheduler noise on shared VMs inflates tail latency; p99.9 and max are the most affected.
- The simulated feed is a software generator on loopback, not a real exchange feed.
- Pricing jobs started from the website share CPUs with the live engine; their timings include that contention.
