"""Streamlit app (streamlit_app.py): loads, compiles the pricer if needed, and every tab runs a real job without errors.
Needs `pip install streamlit==1.68.0` plus g++ and cmake.   Run:  python3 -m unittest backend.tests.test_streamlit_app -v
"""
import os
import unittest

try:
    from streamlit.testing.v1 import AppTest
except ImportError:                                         # streamlit is optional for the rest of the project
    AppTest = None

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "streamlit_app.py")


@unittest.skipIf(AppTest is None, "streamlit is not installed")
class StreamlitApp(unittest.TestCase):
    def app(self):
        at = AppTest.from_file(APP, default_timeout=600)
        at.run()
        self.assertEqual([e.value for e in at.exception], [])
        return at

    def click(self, at, key):
        next(b for b in at.button if b.key == key).click()
        at.run()
        self.assertEqual([e.value for e in at.exception], [])

    def test_every_tab_runs_a_real_job(self):
        at = self.app()
        self.assertEqual([t.label for t in at.tabs], ["Price and convergence", "Greeks check", "Spot sensitivity", "Scenarios", "About"])
        for key in ("run_price", "run_greeks", "run_sens", "run_scen"):
            self.click(at, key)
            self.assertEqual([e.value for e in at.error], [], key)
        values = {m.label: float(m.value) for m in at.metric}
        self.assertAlmostEqual(values["Binomial tree (reference)"], 4.478, delta=0.01)          # the textbook case: S=36, K=40, vol 20%, 50 dates
        self.assertAlmostEqual(values["Monte Carlo (first method)"], values["Binomial tree (reference)"], delta=0.15)

    def test_a_bad_book_is_refused_with_a_message(self):
        at = self.app()
        next(t for t in at.text_input if t.label.startswith("Book")).set_value("not a book")
        self.click(at, "run_scen")
        self.assertEqual(len(at.error), 1)
        self.assertIn("strike:quantity", at.error[0].value)


if __name__ == "__main__":
    unittest.main()
