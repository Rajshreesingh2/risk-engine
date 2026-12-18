#!/usr/bin/env python3
"""Drives the real stack through the HTTP API and prints what happens: live risk, a price shock, a pricing job,
a configuration change, and a refused configuration. Starts its own backend. Usage: python3 scripts/demo_web.py"""
import http.client, json, os, socket, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]


def call(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
    r = c.getresponse()
    return r.status, json.loads(r.read())


def show(label):
    st = call("GET", "/api/status")[1]
    e, p = st["engine"], st["portfolio"]
    if not e or not e["risk"]:
        print(f"{label:<28} engine {st['connection']['state']}")
        return st
    r = e["risk"]
    print(f"{label:<28} spot {e['market']['spot']:8.3f}  value {p['value']:8.4f}  delta {p['delta']:8.4f}  gamma {p['gamma']:7.4f}  "
          f"{'reliable  ' if r['reliable'] else 'UNRELIABLE'}  move {r['move_pct']:+6.2f}%  {'' if r['reliable'] else r['reason_text']}")
    return st


def wait(pred, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        try:
            st = call("GET", "/api/status")[1]
            if pred(st):
                return st
        except OSError:                                   # the backend is still starting
            pass
        time.sleep(0.2)
    raise SystemExit("timed out")


backend = subprocess.Popen([sys.executable, "-m", "backend", "--port", str(PORT), "--web", "/none"], cwd=ROOT,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    st = wait(lambda s: s["connection"]["state"] == "connected" and s["portfolio"])
    print(f"Source: {st['source']['label']}\n")
    print("1. Live risk (engine repricing 20,000 paths; delta-gamma updates in between)")
    for i in range(5):
        show(f"   t+{i * 0.6:.1f}s"); time.sleep(0.6)
    d = call("GET", "/api/status")[1]["derived"]
    print(f"   throughput {d['throughput']['ticks_per_s']:.0f} updates/s; update-to-risk p50 {d['latency']['fast']['p50_us']:.1f} us, "
          f"p99 {d['latency']['fast']['p99_us']:.1f} us, p99.9 {d['latency']['fast']['p999_us']:.1f} us (this VM, last 10 s)\n")

    print("2. A -6% price shock through the simulator, then recovery")
    call("POST", "/api/sim/command", {"cmd": "jump", "pct": -6})
    for i in range(6):
        show(f"   t+{i * 0.15:.2f}s"); time.sleep(0.15)
    time.sleep(1); show("   settled"); print()

    print("3. Pricing job through the API (100,000 + 100,000 paths, 2 threads), compared with the tree")
    st, r = call("POST", "/api/price", {"train_paths": 100000, "price_paths": 100000, "threads": 2})
    jid = r["job"]["id"]
    while True:
        job = call("GET", f"/api/jobs/{jid}")[1]["job"]
        if job["status"] != "running":
            break
        time.sleep(0.2)
    res = job["result"]
    print(f"   tree reference {res['tree']['price']:.4f} ({res['tree']['steps']} steps)")
    for run in res["runs"]:
        print(f"   {run['name']:<24} {run['price']:.4f} +/- {run['ci95']:.4f}   error {run['price_error']:+.4f}   delta {run['delta']:+.4f}   {run['total_ms']:.0f} ms")
    print()

    print("4. Change the book and path count (the engine restarts)")
    st, r = call("PUT", "/api/config", {"engine": {"paths": 40000, "book": [{"strike": 36, "quantity": 1}, {"strike": 40, "quantity": 2}]}})
    print(f"   PUT /api/config -> {st} {r}")
    wait(lambda s: s["portfolio"] and len(s["portfolio"]["positions"]) == 2)
    st = show("   two-position book")
    for q in st["portfolio"]["positions"]:
        print(f"      strike {q['strike']:.0f} x {q['quantity']:.0f}: value {q['value']:.4f}  delta {q['delta_total']:+.4f}  gamma {q['gamma_total']:+.4f}")
    print()

    print("5. A configuration that does not fit the memory budget is refused and rolled back")
    st, r = call("PUT", "/api/config", {"engine": {"paths": 2000000, "threads": 8, "memory_mb": 16}})
    print(f"   PUT /api/config -> {st}\n   {r['error']}")
    wait(lambda s: s["connection"]["state"] == "connected" and s["portfolio"])
    show("   after rollback")
    print()

    print("6. Kill the engine process; the backend restarts it")
    pid = call("GET", "/api/status")[1]["connection"]["engine_pid"]
    os.kill(pid, 9)
    time.sleep(0.5); show("   just after kill")
    wait(lambda s: s["connection"]["state"] == "connected" and s["connection"]["engine_pid"] not in (None, pid) and s["portfolio"])
    show("   after restart")
finally:
    backend.terminate(); backend.wait(10)
