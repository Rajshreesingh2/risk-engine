#!/usr/bin/env python3
"""Container entry point: the backend, and optionally the live price feed, as one supervised unit.

Environment:
  RISK_LIVE_FEED   unset or empty: the backend starts its own simulator (the default).
                   "coinbase" or "binance": the backend starts without the simulator and scripts/live_feed.py feeds it real trades.
  RISK_LIVE_ASSET  btc (default) or eth
  RISK_LIVE_REBASE scale the price so the first trade maps to this level (default 40, so the default book is at the money; 0 turns it off)
  RISK_LIVE_RATE   risk-free rate sent with the feed (default 0.05)
  RISK_LIVE_URL    override the websocket URL (tests only)
Everything else (PORT, RISK_ADMIN_TOKEN, RISK_ALLOWED_HOSTS, ...) is read by the backend itself.

If the backend exits, the feed is stopped and this program exits with the backend's code, so the platform restarts the container.
If the feed exits on its own it is restarted with a growing delay; the website shows a silent feed meanwhile.
"""
import os
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FEED_PORT = 30001


def feed_command(env) -> list | None:
    source = env.get("RISK_LIVE_FEED", "").strip().lower()
    if not source:
        return None
    if source not in ("coinbase", "binance"):
        sys.exit(f"RISK_LIVE_FEED must be empty, 'coinbase' or 'binance', got '{source}'")
    asset = env.get("RISK_LIVE_ASSET", "btc").strip().lower()
    if asset not in ("btc", "eth"):
        sys.exit(f"RISK_LIVE_ASSET must be 'btc' or 'eth', got '{asset}'")
    cmd = [sys.executable, os.path.join(HERE, "live_feed.py"), "--source", source, "--asset", asset, "--port", str(FEED_PORT),
           "--rebase", env.get("RISK_LIVE_REBASE", "40"), "--rate", env.get("RISK_LIVE_RATE", "0.05")]
    if env.get("RISK_LIVE_URL"):
        cmd += ["--url", env["RISK_LIVE_URL"]]
    return cmd


def main(argv=None, env=None) -> int:
    env = dict(os.environ if env is None else env)
    argv = list(sys.argv[1:] if argv is None else argv)
    feed = feed_command(env)
    backend = [sys.executable, "-m", "backend"] + (["--no-sim", "--feed-port", str(FEED_PORT)] if feed else []) + argv
    stop = threading.Event()
    procs = {}

    def supervise_feed():
        delay = 2.0
        while not stop.is_set():
            started = time.time()
            procs["feed"] = subprocess.Popen(feed, cwd=ROOT, env=env)
            while procs["feed"].poll() is None and not stop.is_set():
                time.sleep(0.5)
            if stop.is_set():
                return
            print(f"run_public: the live feed exited with code {procs['feed'].returncode}; restarting in {delay:g} s", flush=True)
            delay = 2.0 if time.time() - started > 60 else min(60.0, delay * 2)
            stop.wait(delay)

    main_proc = subprocess.Popen(backend, cwd=ROOT, env=env)
    procs["backend"] = main_proc

    def terminate(*_):
        stop.set()
        for p in procs.values():
            if p.poll() is None:
                p.terminate()
    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGINT, terminate)

    if feed:
        threading.Thread(target=supervise_feed, daemon=True).start()
    code = main_proc.wait()
    stop.set()
    for name in ("feed",):
        p = procs.get(name)
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
    return code


if __name__ == "__main__":
    sys.exit(main())
