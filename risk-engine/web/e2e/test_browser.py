"""Browser tests (Playwright, Chromium) against the real backend, engine and simulator.

Run from the repository root after building the engine and the web app:
    cmake -S . -B build && cmake --build build -j && (cd web && npm ci && npm run build)
    python3 -m unittest web.e2e.test_browser -v
Two stacks are started: one open local instance (full control) and one secured instance with an admin token.
"""
import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.request

from playwright.sync_api import sync_playwright, expect

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOKEN = "correct-horse-battery-staple"
PAGES = [("/", "Overview"), ("/market", "Live market"), ("/risk", "Risk analytics"), ("/pricing", "Pricing engine"), ("/performance", "Performance"),
         ("/feed", "Market feed"), ("/system", "System health"), ("/configuration", "Configuration")]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def launch(env_extra=None):
    port = free_port()
    p = subprocess.Popen([sys.executable, "-m", "backend", "--port", str(port)], cwd=ROOT, env={**os.environ, **(env_extra or {}), "RISK_LOG": "off"},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.time() + 40
    while time.time() < end:
        try:
            if urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=2).status == 200:
                return p, port
        except Exception:
            time.sleep(0.3)
    p.kill()
    raise AssertionError("backend never became ready")


def api(port, path, token=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Authorization": f"Bearer {token}"} if token else {})
    return json.load(urllib.request.urlopen(req, timeout=5))


class Base(unittest.TestCase):
    secured = False

    @classmethod
    def setUpClass(cls):
        if not os.path.exists(os.path.join(ROOT, "web", "dist", "index.html")):
            raise unittest.SkipTest("web/dist is not built")
        env = {"RISK_ADMIN_TOKEN": TOKEN, "RISK_ALLOWED_HOSTS": "127.0.0.1,localhost"} if cls.secured else {}
        cls.proc, cls.port = launch(env)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()
        cls.base = f"http://127.0.0.1:{cls.port}/#"

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.proc.terminate(); cls.proc.wait(10)

    def setUp(self):
        self.ctx = self.browser.new_context(viewport={"width": 1400, "height": 900})
        self.page = self.ctx.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and self.errors.append(m.text))
        self.page.set_default_timeout(20000)

    def tearDown(self):
        self.ctx.close()


class LocalInstance(Base):
    def test_every_page_renders_without_errors(self):
        for path, title in PAGES:
            self.page.goto(self.base + path)
            expect(self.page.get_by_role("heading", level=1, name=title)).to_be_visible()
        self.assertEqual(self.errors, [])

    def test_live_data_updates(self):
        self.page.goto(self.base + "/market")
        expect(self.page.get_by_text("Waiting for the first update")).to_have_count(0)
        before = api(self.port, "/api/status")["engine"]["market"]["seq"]
        time.sleep(1.5)
        self.assertGreater(api(self.port, "/api/status")["engine"]["market"]["seq"], before)

    def test_reprice_now_is_counted_by_the_engine(self):
        self.page.goto(self.base + "/")
        n0 = api(self.port, "/api/status")["engine"]["pricing"]["manual_requests"]
        self.page.get_by_role("button", name="Reprice now").click()
        end = time.time() + 15
        while time.time() < end and api(self.port, "/api/status")["engine"]["pricing"]["manual_requests"] <= n0:
            time.sleep(0.3)
        self.assertGreater(api(self.port, "/api/status")["engine"]["pricing"]["manual_requests"], n0)

    def test_pause_resume_and_reset_simulation(self):
        self.page.goto(self.base + "/")
        self.page.get_by_role("button", name="Pause feed").click()
        expect(self.page.get_by_role("button", name="Start feed")).to_be_visible()
        end = time.time() + 10
        while time.time() < end and not api(self.port, "/api/status")["sim"]["paused"]:
            time.sleep(0.3)
        self.assertTrue(api(self.port, "/api/status")["sim"]["paused"])
        self.page.get_by_role("button", name="Start feed").click()
        expect(self.page.get_by_role("button", name="Pause feed")).to_be_visible()
        self.page.get_by_role("button", name="Reset simulation").click()
        expect(self.page.get_by_text("Simulation reset")).to_be_visible()

    def test_pricing_run_shows_result_and_convergence(self):
        self.page.goto(self.base + "/pricing")
        self.page.get_by_label("Training paths").fill("20000"); self.page.get_by_label("Pricing paths").fill("20000"); self.page.get_by_label("Tree steps").fill("500")
        self.page.get_by_role("button", name="Run pricing").click()
        expect(self.page.get_by_role("heading", name="Result")).to_be_visible()
        expect(self.page.get_by_role("heading", name="Convergence")).to_be_visible()
        self.assertEqual(self.errors, [])

    def test_scenario_grid(self):
        self.page.goto(self.base + "/risk")
        self.page.get_by_role("button", name="Run scenarios").click()
        expect(self.page.get_by_label("Profit and loss grid")).to_be_visible()
        expect(self.page.get_by_text("Named stress scenarios")).to_be_visible()

    def test_over_budget_configuration_is_refused_and_engine_survives(self):
        self.page.goto(self.base + "/configuration")
        self.page.get_by_label("Pricing paths").first.fill("2000000")
        self.page.get_by_label("Memory budget (MiB)").fill("16")
        self.page.get_by_role("button", name="Apply changes").click()
        expect(self.page.get_by_text("Not applied")).to_be_visible()
        end = time.time() + 30
        while time.time() < end and api(self.port, "/api/status")["connection"]["state"] != "connected":
            time.sleep(0.5)
        self.assertEqual(api(self.port, "/api/status")["connection"]["state"], "connected")

    def test_engine_stop_shows_honest_empty_state_then_recovers(self):
        self.page.goto(self.base + "/configuration")
        self.page.get_by_role("button", name="Stop engine", exact=True).click()
        self.page.goto(self.base + "/risk")
        expect(self.page.get_by_text("No live data")).to_be_visible()
        self.page.goto(self.base + "/configuration")
        self.page.get_by_role("button", name="Start engine", exact=True).click()
        self.page.goto(self.base + "/risk")
        expect(self.page.get_by_role("heading", name="Exposure by position")).to_be_visible()

    def test_tablet_viewport_has_no_horizontal_scroll(self):
        self.page.set_viewport_size({"width": 820, "height": 1100})
        for path, _ in PAGES[:3]:
            self.page.goto(self.base + path)
            time.sleep(0.8)
            self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 830, path)


class SecuredInstance(Base):
    secured = True

    def test_viewer_is_read_only_then_admin_can_control(self):
        self.page.goto(self.base + "/configuration")
        expect(self.page.get_by_text("Read-only", exact=True)).to_be_visible()
        expect(self.page.get_by_role("button", name="Stop engine", exact=True)).to_be_disabled()
        expect(self.page.get_by_role("button", name="Apply changes")).to_be_disabled()
        self.page.get_by_role("button", name="Admin sign-in").click()
        self.page.get_by_label("Admin token").fill("wrong-token-value")
        self.page.get_by_role("button", name="Sign in").click()
        expect(self.page.get_by_role("alert")).to_be_visible()
        self.page.get_by_label("Admin token").fill(TOKEN)
        self.page.get_by_role("button", name="Sign in").click()
        expect(self.page.get_by_text("Sign out")).to_be_visible()
        expect(self.page.get_by_role("button", name="Restart engine")).to_be_enabled()

    def test_viewer_can_request_repricing_but_not_control_the_simulator(self):
        self.page.goto(self.base + "/")
        expect(self.page.get_by_role("button", name="Reprice now")).to_be_enabled()
        expect(self.page.get_by_role("button", name="Pause feed")).to_be_disabled()


if __name__ == "__main__":
    unittest.main()
