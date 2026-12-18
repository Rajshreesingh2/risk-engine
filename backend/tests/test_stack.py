"""End-to-end tests of the real stack: backend + C++ engine + simulator + price jobs. Needs the C++ build.
Run:  python3 -m unittest backend.tests.test_stack -v
"""
import http.client
import json
import os
import socket
import subprocess
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Stack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = subprocess.Popen([sys.executable, "-m", "backend", "--port", str(cls.port), "--web", "/nonexistent"],
                                    cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.wait_for(lambda s: s["connection"]["state"] == "connected" and s["portfolio"], 20)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)

    # ---- helpers ----
    @classmethod
    def call(cls, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=30)
        h = {"Content-Type": "application/json"} if body is not None or raw is not None else {}
        h.update(headers or {})
        c.request(method, path, body=raw if raw is not None else (json.dumps(body) if body is not None else None), headers=h)
        r = c.getresponse()
        data = r.read()
        try:
            return r.status, json.loads(data)
        except ValueError:
            return r.status, data

    @classmethod
    def wait_for(cls, pred, timeout):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            try:
                last = cls.call("GET", "/api/status")[1]
                if pred(last):
                    return last
            except OSError:
                pass
            time.sleep(0.25)
        raise AssertionError(f"condition not reached; last status: {json.dumps(last)[:400]}")

    def restore(self):
        self.call("PUT", "/api/config", {"engine": {"paths": 20000, "threads": 1, "buckets": 10, "memory_mb": 2048, "max_move_pct": 0.5,
                                                    "book": [{"strike": 40, "quantity": 1}]},
                                         "sim": {"vol": 0.2, "rf": 0.06, "drop": 0.0}})
        self.call("POST", "/api/sim/command", {"cmd": "resume"})
        self.call("POST", "/api/sim/command", {"cmd": "feed", "feed": "a", "on": True})
        self.wait_for(lambda s: s["connection"]["state"] == "connected" and s["portfolio"], 20)

    # ---- tests ----
    def test_live_values_are_real(self):
        s = self.wait_for(lambda s: s["engine"] and s["engine"]["risk"] and s["engine"]["risk"]["reliable"], 20)
        self.assertEqual(s["source"]["kind"], "simulated")
        e = s["engine"]
        self.assertGreater(e["market"]["spot"], 30)
        self.assertLess(e["market"]["spot"], 42)
        self.assertEqual(e["market"]["vol"], 0.2)
        # a one-position put book at strike 40 must be worth about the tree value, scaled by moneyness
        self.assertTrue(3.5 < s["portfolio"]["value"] < 7.5, s["portfolio"]["value"])
        self.assertLess(s["portfolio"]["delta"], 0)
        self.assertGreater(s["portfolio"]["gamma"], 0)
        self.assertGreater(s["derived"]["throughput"]["ticks_per_s"], 100)
        self.assertEqual(s["engine"]["feeds"]["gaps"], 0)

    def test_pricing_run_matches_tree(self):
        st, r = self.call("POST", "/api/price", {"train_paths": 50000, "price_paths": 50000, "threads": 1})
        self.assertEqual(st, 202, r)
        jid = r["job"]["id"]
        job = None
        for _ in range(200):
            job = self.call("GET", f"/api/jobs/{jid}")[1]["job"]
            if job["status"] != "running":
                break
            time.sleep(0.2)
        self.assertEqual(job["status"], "done", job)
        res = job["result"]
        self.assertAlmostEqual(res["tree"]["price"], 4.478, delta=0.003)
        for run in res["runs"]:
            self.assertLess(abs(run["price_error"]), 0.08)
            self.assertGreater(run["ci95"], 0)

    def test_pricing_rejects_bad_input_and_over_budget(self):
        self.assertEqual(self.call("POST", "/api/price", {"spot": -1})[0], 400)
        self.assertEqual(self.call("POST", "/api/price", {"bogus": 1})[0], 400)
        self.assertEqual(self.call("POST", "/api/price", {"spot": "x"})[0], 400)
        st, r = self.call("POST", "/api/price", {"train_paths": 5000000, "price_paths": 5000000, "dates": 400, "memory_mb": 64})
        self.assertEqual(st, 202)
        for _ in range(100):
            job = self.call("GET", f"/api/jobs/{r['job']['id']}")[1]["job"]
            if job["status"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(job["status"], "error")
        self.assertEqual(job["error"]["kind"], "memory_budget")

    def test_sensitivity(self):
        st, r = self.call("POST", "/api/sensitivity", {"points": 9, "tree_steps": 300})
        self.assertEqual(st, 202)
        for _ in range(100):
            job = self.call("GET", f"/api/jobs/{r['job']['id']}")[1]["job"]
            if job["status"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(job["status"], "done", job)
        self.assertEqual(len(job["result"]["curve"]["spot"]), 9)

    def test_security_checks(self):
        self.assertEqual(self.call("GET", "/api/status", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.call("PUT", "/api/config", {"sim": {"vol": 0.2}}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.call("PUT", "/api/config", raw="{}", headers={"Content-Type": "text/plain"})[0], 400)
        self.assertEqual(self.call("PUT", "/api/config", raw="x" * 20000)[0], 400)
        self.assertEqual(self.call("PUT", "/api/config", raw="not json")[0], 400)
        self.assertEqual(self.call("GET", "/api/nope")[0], 404)
        self.assertEqual(self.call("GET", "/../../etc/passwd")[0], 200)     # no web build: plain text help, never a file
        self.assertEqual(self.call("GET", "/api/history?seconds=abc")[0], 400)

    def test_config_validation(self):
        for bad in ({"engine": {"paths": 10}}, {"engine": {"threads": 1.5}}, {"engine": {"bogus": 1}}, {"sim": {"vol": 9}},
                    {"engine": {"book": []}}, {"engine": {"book": [{"strike": 40, "quantity": 0}]}},
                    {"engine": {"book": [{"strike": -1, "quantity": 1}]}}, {"other": 1}, []):
            self.assertEqual(self.call("PUT", "/api/config", bad)[0], 400, bad)

    def test_config_change_restarts_engine_and_bad_memory_rolls_back(self):
        try:
            st, r = self.call("PUT", "/api/config", {"engine": {"paths": 30000, "book": [{"strike": 36, "quantity": 1}, {"strike": 40, "quantity": 2}]}})
            self.assertEqual((st, r["engine_restarted"]), (200, True), r)
            s = self.wait_for(lambda s: s["portfolio"] and len(s["portfolio"]["positions"]) == 2, 20)
            self.assertEqual(s["engine"]["config"]["paths"], 30000)
            # memory budget too small for the configuration: engine refuses, backend rolls back to the working config
            st, r = self.call("PUT", "/api/config", {"engine": {"paths": 2000000, "threads": 8, "memory_mb": 16}})
            self.assertEqual(st, 409, r)
            self.assertTrue(r["rolled_back"])
            self.assertIn("memory budget", r["error"])
            s = self.wait_for(lambda s: s["connection"]["state"] == "connected" and s["portfolio"], 20)
            self.assertEqual(s["config"]["engine"]["paths"], 30000)
            self.assertIsNotNone(s["connection"]["config_error"])
        finally:
            self.restore()

    def test_shock_makes_risk_unreliable_then_recovers(self):
        try:
            # Slow the repricer down (300,000 paths, about a second each) so the unreliable window is several telemetry
            # samples wide instead of one or two.
            self.assertEqual(self.call("PUT", "/api/config", {"engine": {"paths": 300000}})[0], 200)
            self.wait_for(lambda s: s["engine"] and s["engine"]["risk"] and s["engine"]["risk"]["reliable"], 30)
            self.assertEqual(self.call("POST", "/api/sim/command", {"cmd": "jump", "pct": -6})[0], 200)
            # The unreliable window lasts only until the next repricing (a few hundred ms), so read it from the
            # 4 Hz history the backend keeps rather than hoping a poll lands inside it.
            time.sleep(3)
            pts = [p for p in self.call("GET", "/api/history?seconds=15")[1]["points"] if p]
            bad = [p for p in pts if p["reliable"] is False]
            self.assertTrue(bad, "no unreliable sample after a 6% jump")
            self.assertTrue(any(abs(p["move_pct"]) > 0.5 for p in bad))
            self.wait_for(lambda s: s["engine"] and s["engine"]["risk"] and s["engine"]["risk"]["reliable"], 20)
        finally:
            self.restore()

    def test_feed_failover(self):
        try:
            self.assertEqual(self.call("POST", "/api/sim/command", {"cmd": "feed", "feed": "a", "on": False})[0], 200)
            s = self.wait_for(lambda s: s["engine"] and s["engine"]["feeds"]["a"]["down"], 10)
            self.assertFalse(s["engine"]["feeds"]["b"]["down"])
            self.assertTrue(s["engine"]["risk"] is not None)
        finally:
            self.restore()

    def test_engine_stop_and_start(self):
        try:
            self.assertEqual(self.call("POST", "/api/engine/stop", {})[0], 200)
            s = self.wait_for(lambda s: s["connection"]["state"] == "stopped", 10)
            self.assertIsNone(s["engine"])
            self.assertIsNone(s["portfolio"])
            self.assertEqual(self.call("POST", "/api/engine/start", {})[0], 200)
            self.wait_for(lambda s: s["connection"]["state"] == "connected" and s["portfolio"], 20)
        finally:
            self.restore()

    def test_engine_crash_is_restarted(self):
        s = self.call("GET", "/api/status")[1]
        pid = s["connection"]["engine_pid"]
        os.kill(pid, 9)
        s = self.wait_for(lambda s: s["connection"]["state"] == "connected" and s["connection"]["engine_pid"] not in (None, pid)
                          and s["portfolio"], 30)
        self.assertGreaterEqual(s["connection"]["starts"], 2)

    def test_history_and_stream(self):
        st, h = self.call("GET", "/api/history?seconds=30")
        self.assertEqual(st, 200)
        pts = [p for p in h["points"] if p]
        self.assertGreater(len(pts), 4)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/api/stream")
        r = c.getresponse()
        self.assertEqual(r.headers["Content-Type"], "text/event-stream")
        line = b""
        while not line.startswith(b"data:"):
            line = r.fp.readline()
        self.assertIn("connection", json.loads(line[5:]))
        c.close()


if __name__ == "__main__":
    unittest.main()
