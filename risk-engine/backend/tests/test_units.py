import unittest
from backend import telemetry as t, validate as v


class Units(unittest.TestCase):
    def test_bucket_width_matches_engine(self):
        self.assertEqual(t.bucket_width(5), 1)
        self.assertEqual(t.bucket_width(8), 1)       # [8,9)
        self.assertEqual(t.bucket_width(16), 2)      # [16,18)
        self.assertEqual(t.bucket_width(1024), 128)  # [1024,1152)

    def test_percentile(self):
        b = {100.0: 90, 1000.0: 9, 100000.0: 1}
        self.assertLess(t.percentile(b, 0.5), 110)
        self.assertGreater(t.percentile(b, 0.99), 1000)
        self.assertLess(t.percentile(b, 0.99), 1200)
        self.assertGreater(t.percentile(b, 0.999), 100000)
        self.assertIsNone(t.percentile({}, 0.5))

    def test_diff(self):
        new = {"b": [[10, 5], [20, 7]]}
        old = {"b": [[10, 5], [20, 2]]}
        self.assertEqual(t.diff_hist(new, old), {20.0: 5})

    def test_validation(self):
        cfg = v.default_config()
        new, restart, sim = v.merge_config(cfg, {"sim": {"vol": 0.3}})
        self.assertFalse(restart); self.assertEqual(sim, {"vol": 0.3})
        _, restart, _ = v.merge_config(cfg, {"engine": {"paths": 5000}})
        self.assertTrue(restart)
        for bad in ({"engine": {"paths": True}}, {"engine": {"paths": float("nan")}}, {"sim": {"rate": 0}}):
            with self.assertRaises(v.ValidationError):
                v.merge_config(cfg, bad)
        self.assertEqual(v.book_text([{"strike": 40.0, "quantity": 2.0}]), "40.0:2.0")


if __name__ == "__main__":
    unittest.main()
