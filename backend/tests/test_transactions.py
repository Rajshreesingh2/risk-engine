"""Configuration changes are all-or-nothing, and two instances can share a machine. Needs the C++ build.
Run:  python3 -m unittest backend.tests.test_transactions -v
"""
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from backend import validate
from backend.manager import Manager
from backend.telemetry import Hub, TelemetryServer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUILD = os.path.join(ROOT, "build")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(port, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path)
    return json.loads(c.getresponse().read())


def put(port, path, body):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=40)
    c.request("PUT", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
    r = c.getresponse()
    return r.status, json.loads(r.read())


def wait(pred, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if pred():
                return True
        except OSError:
            pass
        time.sleep(0.25)
    return False


def start_backend(port, extra=()):
    return subprocess.Popen([sys.executable, "-m", "backend", "--port", str(port), "--web", "/nonexistent", *extra], cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class TwoInstances(unittest.TestCase):
    def test_two_backends_run_side_by_side_without_sharing_anything(self):
        p1, p2 = free_port(), free_port()
        a, b = start_backend(p1), start_backend(p2)
        try:
            for port in (p1, p2):
                self.assertTrue(wait(lambda: get(port, "/api/status")["connection"]["state"] == "connected"), f"instance on {port} never connected")
            # each instance owns its own shared-memory object
            self.assertTrue(os.path.exists(f"/dev/shm/risk_engine_{p1}") and os.path.exists(f"/dev/shm/risk_engine_{p2}"))
            # and its own feed: change the simulated volatility on one, the other must not follow
            st, _ = put(p1, "/api/config", {"sim": {"vol": 0.6}})
            self.assertEqual(st, 200)
            self.assertAlmostEqual(get(p1, "/api/config")["config"]["sim"]["vol"], 0.6)
            self.assertAlmostEqual(get(p2, "/api/config")["config"]["sim"]["vol"], 0.2)
            time.sleep(2)
            m1, m2 = (get(p, "/api/status")["engine"]["market"]["seq"] for p in (p1, p2))
            self.assertGreater(m1, 0); self.assertGreater(m2, 0)
        finally:
            for p in (a, b):
                p.terminate(); p.wait(10)

    def test_bad_instance_name_is_refused(self):
        p = start_backend(free_port(), ("--instance", "../etc"))
        self.assertNotEqual(p.wait(10), 0)


class Transactional(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = start_backend(cls.port)
        assert wait(lambda: get(cls.port, "/api/status")["connection"]["state"] == "connected")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(10)

    def test_refused_engine_change_leaves_the_simulator_untouched(self):
        before = get(self.port, "/api/config")["config"]
        st, res = put(self.port, "/api/config", {"engine": {"paths": 2_000_000, "memory_mb": 16}, "sim": {"vol": 0.77}})
        self.assertFalse(res["ok"]); self.assertTrue(res.get("rolled_back"))
        self.assertTrue(wait(lambda: get(self.port, "/api/status")["connection"]["state"] == "connected", 30))
        after = get(self.port, "/api/config")["config"]
        self.assertEqual(before, after)
        self.assertNotAlmostEqual(after["sim"]["vol"], 0.77)

    def test_valid_combined_change_commits_both(self):
        st, res = put(self.port, "/api/config", {"engine": {"paths": 30000}, "sim": {"rate": 500}})
        self.assertTrue(res["ok"], res)
        cfg = get(self.port, "/api/config")["config"]
        self.assertEqual((cfg["engine"]["paths"], cfg["sim"]["rate"]), (30000, 500))
        self.assertTrue(wait(lambda: get(self.port, "/api/status")["connection"]["state"] == "connected", 20))


class SimulatorRejectsAfterEngineRestart(unittest.TestCase):
    """The reverse order of failure: the engine accepts its new settings, then the simulator refuses. Both must end up as before."""

    def test_engine_is_rolled_back_when_the_simulator_refuses(self):
        tmp = tempfile.mkdtemp(prefix="txn-")
        hub = Hub(); tel = TelemetryServer(os.path.join(tmp, "t.sock"), hub)
        m = Manager(BUILD, tel.path, hub, use_sim=True, instance="txn%d" % os.getpid(), feed_port=free_port() % 20000 + 31000)
        sent = []
        real = m.sim_command

        def flaky(line):
            sent.append(line)
            if line.startswith("set") and "vol=0.9" in line:
                return {"ok": False, "error": "injected refusal"}
            return real(line)
        try:
            tel.start() if hasattr(tel, "start") else None
            m.start()
            ok, why = m.wait_connected(20)
            self.assertTrue(ok, why)
            m.sim_command = flaky
            old = {k: dict(v) if isinstance(v, dict) else v for k, v in m.cfg.items()}
            res = m.apply_config({"engine": {"paths": 25000}, "sim": {"vol": 0.9}})
            self.assertFalse(res["ok"]); self.assertTrue(res["rolled_back"])
            self.assertEqual(m.cfg["engine"], old["engine"]); self.assertEqual(m.cfg["sim"], old["sim"])
            ok, why = m.wait_connected(20)
            self.assertTrue(ok, why)
            self.assertTrue(any(line.startswith("set") and "vol=" in line and "0.9" not in line for line in sent[1:]), "touched keys were not put back")
        finally:
            m.shutdown()


if __name__ == "__main__":
    unittest.main()
