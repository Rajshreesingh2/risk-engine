"""Container entry point (scripts/run_public.py): with RISK_LIVE_FEED set, the backend runs without the simulator and the engine receives
prices from the feed program (here a local fake exchange); stopping the launcher stops everything.
Needs the C++ build (build/engine).   Run:  python3 -m unittest backend.tests.test_run_public -v
"""
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.request

from backend.tests.test_live_feed import FakeExchange, text_frame

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
        return json.loads(r.read())


@unittest.skipUnless(os.path.exists(os.path.join(ROOT, "build", "engine")), "build the C++ programs first")
class RunPublic(unittest.TestCase):
    def test_live_feed_mode_feeds_the_engine_and_shuts_down_cleanly(self):
        def script(conn, ex):
            price = 90000.0
            while not ex.stop.is_set():
                price += 1.0
                conn.sendall(text_frame(json.dumps({"e": "trade", "p": f"{price:.2f}"})))
                time.sleep(0.2)

        ex = FakeExchange(script)
        self.addCleanup(ex.close)
        port = free_port()
        env = {**os.environ, "PORT": str(port), "RISK_LIVE_FEED": "binance", "RISK_LIVE_URL": f"ws://127.0.0.1:{ex.port}/",
               "RISK_LIVE_REBASE": "40", "RISK_LOG": "off", "RISK_INSTANCE": f"rp{port}"}
        p = subprocess.Popen([sys.executable, os.path.join(ROOT, "scripts", "run_public.py"), "--web", "/nonexistent"], cwd=ROOT, env=env,
                             stdout=open(os.path.join(ROOT, "build", "run_public_test.log"), "w"), stderr=subprocess.STDOUT, start_new_session=True)
        try:
            deadline, status = time.time() + 40, None
            while time.time() < deadline:
                try:
                    st = get(port, "/api/status")
                    e = st.get("engine")
                    if e and e.get("market") and e["market"].get("seq", 0) > 0 and (e.get("risk") or {}).get("reliable"):
                        status = st
                        break
                except OSError:
                    pass
                time.sleep(0.5)
            self.assertIsNotNone(status, "the engine never reported a reliable market from the live feed")
            self.assertEqual(status["source"]["kind"], "external")           # no simulator was started
            self.assertAlmostEqual(status["engine"]["market"]["spot"], 40.0, delta=0.5)       # first trade rebased to 40
            self.assertIsNone(status["sim"])
        finally:
            os.killpg(p.pid, signal.SIGTERM)                                    # what the platform sends on shutdown
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                self.fail("the launcher did not stop within 15 s of SIGTERM")
        time.sleep(1.0)
        left = subprocess.run(["pgrep", "-f", f"rp{port}|--feed-port 30001.*{port}"], capture_output=True, text=True).stdout.split()
        self.assertEqual(left, [], "child processes were left running")

    def test_bad_settings_are_refused(self):
        for env in ({"RISK_LIVE_FEED": "kraken"}, {"RISK_LIVE_FEED": "coinbase", "RISK_LIVE_ASSET": "doge"}):
            r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "run_public.py")], cwd=ROOT, env={**os.environ, **env},
                               capture_output=True, text=True, timeout=20)
            self.assertNotEqual(r.returncode, 0, env)


if __name__ == "__main__":
    unittest.main()
