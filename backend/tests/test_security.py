"""Access control, limits, health checks and the new engine controls, against the real stack with an admin token set."""
import http.client
import json
import os
import socket
import subprocess
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOKEN = "correct-horse-battery-staple"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(port, env_extra, args=()):
    env = {**os.environ, **env_extra}
    return subprocess.Popen([sys.executable, "-m", "backend", "--port", str(port), "--web", "/nonexistent", *args], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class PlatformHostName(unittest.TestCase):
    def test_render_host_name_is_used_only_when_none_is_configured(self):
        from backend.security import Settings
        env = {"RENDER_EXTERNAL_HOSTNAME": "Risk-Engine-ab12.onrender.com", "RISK_ADMIN_TOKEN": TOKEN, "RISK_HOST": "0.0.0.0"}
        self.assertEqual(Settings.from_env("127.0.0.1", 8080, env).allowed_hosts, {"risk-engine-ab12.onrender.com"})
        self.assertEqual(Settings.from_env("127.0.0.1", 8080, {**env, "RISK_ALLOWED_HOSTS": "mine.example"}).allowed_hosts, {"mine.example"})
        self.assertEqual(Settings.from_env("127.0.0.1", 8080, {"RISK_ADMIN_TOKEN": TOKEN}).allowed_hosts, set())


class Startup(unittest.TestCase):
    def test_refuses_unsafe_public_settings(self):
        for env, args in (({}, ["--host", "0.0.0.0"]),                                        # no token, no host names
                          ({"RISK_ADMIN_TOKEN": "short"}, []),                                  # token too short
                          ({"RISK_ADMIN_TOKEN": TOKEN}, ["--host", "0.0.0.0"]),                 # no allowed host names
                          ({"RISK_ADMIN_TOKEN": TOKEN, "RISK_ALLOWED_HOSTS": "x.example"}, ["--host", "not-an-ip"])):
            p = start(free_port(), env, args)
            try:
                self.assertEqual(p.wait(10), 2, (env, args))
            finally:
                if p.poll() is None:
                    p.kill()


class Secured(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = start(cls.port, {"RISK_ADMIN_TOKEN": TOKEN, "RISK_ALLOWED_HOSTS": "demo.example.com"})
        end = time.time() + 25
        while time.time() < end:
            try:
                st, b = cls.call("GET", "/readyz")
                if st == 200:
                    break
            except OSError:
                pass
            time.sleep(0.25)
        else:
            raise AssertionError("never became ready")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)

    @classmethod
    def call(cls, method, path, body=None, token=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=30)
        h = {"Content-Type": "application/json"} if body is not None else {}
        if token:
            h["Authorization"] = f"Bearer {token}"
        h.update(headers or {})
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        try:
            out = json.loads(data)
        except ValueError:
            out = data
        cls.last_headers = r.headers
        return r.status, out

    def wait_job(self, jid, token=None):
        for _ in range(300):
            job = self.call("GET", f"/api/jobs/{jid}")[1]["job"]
            if job["status"] != "running":
                return job
            time.sleep(0.2)
        self.fail("job did not finish")

    def test_health_endpoints(self):
        st, b = self.call("GET", "/healthz")
        self.assertEqual((st, b["ok"]), (200, True))
        self.assertEqual(self.call("GET", "/readyz")[0], 200)
        self.assertIn("uptime_s", b)

    def test_viewer_is_read_only(self):
        self.assertEqual(self.call("GET", "/api/status")[0], 200)
        self.assertEqual(self.call("GET", "/api/session")[1]["role"], "viewer")
        for method, path, body in (("PUT", "/api/config", {"sim": {"vol": 0.2}}), ("POST", "/api/engine/stop", {}), ("POST", "/api/engine/restart", {}),
                                   ("POST", "/api/sim/command", {"cmd": "pause"}), ("GET", "/api/logs", None)):
            self.assertEqual(self.call(method, path, body)[0], 401, path)
        self.assertEqual(self.call("PUT", "/api/config", {"sim": {"vol": 0.2}}, token="wrong-token-wrong-token")[0], 401)

    def test_admin_can_control(self):
        self.assertEqual(self.call("GET", "/api/session", token=TOKEN)[1]["role"], "admin")
        self.assertEqual(self.call("PUT", "/api/config", {"sim": {"vol": 0.2}}, token=TOKEN)[0], 200)
        self.assertEqual(self.call("GET", "/api/logs", token=TOKEN)[0], 200)
        self.assertEqual(self.call("POST", "/api/sim/command", {"cmd": "reset"}, token=TOKEN)[0], 200)

    def test_login(self):
        self.assertEqual(self.call("POST", "/api/login", {"token": TOKEN})[0], 200)
        self.assertEqual(self.call("POST", "/api/login", {"token": "nope"})[0], 401)

    def test_viewer_job_caps(self):
        st, r = self.call("POST", "/api/price", {"train_paths": 2_000_000})
        self.assertEqual(st, 400)
        self.assertIn("limited", r["error"]["message"])
        st, r = self.call("POST", "/api/price", {"train_paths": 20000, "price_paths": 20000, "threads": 1, "tree_steps": 500})
        self.assertEqual(st, 202)
        self.assertEqual(self.wait_job(r["job"]["id"])["status"], "done")
        self.assertNotIn("extra", r["job"])

    def test_scenario_uses_the_live_book(self):
        st, r = self.call("POST", "/api/scenario", {"tree_steps": 300})
        self.assertEqual(st, 202, r)
        job = self.wait_job(r["job"]["id"])
        self.assertEqual(job["status"], "done", job)
        res = job["result"]
        self.assertEqual(len(res["grid"]["pnl"]), 5)
        self.assertEqual(len(res["scenarios"]), 7)
        self.assertEqual(res["input"]["spot"], res["input"]["spot"])
        crash = next(s for s in res["scenarios"] if "crash" in s["name"])
        self.assertGreater(crash["pnl"], 0)                     # a long put book gains when spot falls

    def test_reprice_now_is_counted_and_rate_limited(self):
        before = self.call("GET", "/api/status")[1]["engine"]["pricing"]["manual_requests"]
        time.sleep(2.2)                                          # let any earlier request's two-second limit lapse
        self.assertEqual(self.call("POST", "/api/engine/reprice", {})[0], 200)
        st, r = self.call("POST", "/api/engine/reprice", {})
        self.assertEqual(st, 429)
        self.assertIn("Retry-After", self.last_headers)
        for _ in range(40):
            now = self.call("GET", "/api/status")[1]["engine"]["pricing"]["manual_requests"]
            if now > before:
                break
            time.sleep(0.1)
        self.assertGreater(now, before)

    def test_host_and_security_headers(self):
        self.assertEqual(self.call("GET", "/api/status", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.call("GET", "/healthz", headers={"Host": "demo.example.com"})[0], 200)
        self.assertEqual(self.call("GET", "/api/status", headers={"Host": "demo.example.com:%d" % self.port})[0], 200)
        self.call("GET", "/api/status")
        self.assertIn("default-src 'self'", self.last_headers["Content-Security-Policy"])
        self.assertEqual(self.last_headers["X-Frame-Options"], "DENY")

    def test_zz_failed_logins_are_rate_limited(self):
        codes = [self.call("POST", "/api/login", {"token": "guess-%d-guess-guess" % i})[0] for i in range(14)]
        self.assertEqual(codes[0], 401)
        self.assertIn(429, codes)


if __name__ == "__main__":
    unittest.main()
