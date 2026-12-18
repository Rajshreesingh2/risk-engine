#!/usr/bin/env python3
"""Reproducible pricing benchmark: repeated runs after warm-up, median and spread, plus the machine description.

    python3 scripts/benchmark.py [--runs 9] [--warmup 2] [--paths 100000] [--threads 1,2] [--out docs/benchmark-results.json]

Numbers are only meaningful for the machine they were measured on. Run this on the hardware you intend to quote, with nothing else running,
and record the output file with the CPU model, kernel and governor it captures.
"""
import argparse, json, os, platform, statistics, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def machine():
    cpu = "unknown"
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip(); break
    except OSError:
        pass
    gov = None
    try:
        gov = open("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor").read().strip()
    except OSError:
        pass
    return {"cpu": cpu, "logical_cpus": os.cpu_count(), "kernel": platform.release(), "governor": gov, "python": platform.python_version(),
            "virtualised_hint": os.path.exists("/sys/hypervisor") or "hypervisor" in open("/proc/cpuinfo").read()}


def once(paths, threads, qr):
    args = [os.path.join(ROOT, "build", "price"), "run", f"train_paths={paths}", f"price_paths={paths}", f"threads={threads}", "tree_steps=500"]
    if qr:
        args.append("qr=1")
    t0 = time.perf_counter()
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
    wall = (time.perf_counter() - t0) * 1000
    j = json.loads(out)
    r = j["runs"][0]
    return {"wall_ms": wall, "train_ms": r["train_ms"], "price_ms": r["price_ms"], "price": r["price"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=9); ap.add_argument("--warmup", type=int, default=2)
    ap.add_argument("--paths", type=int, default=100000); ap.add_argument("--threads", default="1,2")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    report = {"machine": machine(), "runs": a.runs, "warmup": a.warmup, "paths": a.paths, "results": []}
    for th in [int(x) for x in a.threads.split(",")]:
        for _ in range(a.warmup):
            once(a.paths, th, False)
        rows = [once(a.paths, th, False) for _ in range(a.runs)]
        prices = {round(r["price"], 12) for r in rows}
        w = sorted(r["wall_ms"] for r in rows)
        res = {"threads": th, "median_wall_ms": statistics.median(w), "min_wall_ms": w[0], "max_wall_ms": w[-1],
               "median_train_ms": statistics.median(r["train_ms"] for r in rows), "median_price_ms": statistics.median(r["price_ms"] for r in rows),
               "identical_price_every_run": len(prices) == 1}
        report["results"].append(res)
        print(f"threads={th}: median {res['median_wall_ms']:.1f} ms (min {w[0]:.1f}, max {w[-1]:.1f}); deterministic={res['identical_price_every_run']}")
    prices_by_thread = {r["threads"] for r in report["results"]}
    if a.out:
        json.dump(report, open(a.out, "w"), indent=2)
    print(json.dumps(report["machine"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
