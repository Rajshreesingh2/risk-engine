"""Telemetry channel robustness: partial messages, garbage, reconnection, runaway senders. No C++ build needed.
Run:  python3 -m unittest backend.tests.test_telemetry -v
"""
import json
import os
import socket
import tempfile
import time
import unittest

from backend.telemetry import Hub, TelemetryServer


def wait(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "engine_report.json")   # one real report captured from the C++ engine


def sample(seq):
    with open(FIXTURE) as f:
        rep = json.load(f)
    rep["engine"]["market"]["seq"] = seq
    return json.dumps(rep).encode()


class Telemetry(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tel-")
        self.hub = Hub()
        self.srv = TelemetryServer(os.path.join(self.dir, "t.sock"), self.hub)
        self.srv.start()

    def tearDown(self):
        self.srv.close()

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.srv.path)
        return s

    def test_a_message_split_across_many_writes_is_reassembled(self):
        s = self.connect()
        msg = sample(7) + b"\n"
        for i in range(0, len(msg), 5):
            s.sendall(msg[i:i + 5]); time.sleep(0.002)
        self.assertTrue(wait(lambda: self.hub.snapshot() is not None))
        self.assertEqual(self.srv.bad_lines, 0)
        s.close()

    def test_garbage_is_counted_and_does_not_stop_the_stream(self):
        s = self.connect()
        s.sendall(b"not json\n{}\n[1,2]\n" + json.dumps({"engine": "oops"}).encode() + b"\n" + json.dumps({"engine": {}}).encode() + b"\n")
        s.sendall(sample(9) + b"\n")
        self.assertTrue(wait(lambda: self.hub.snapshot() is not None), "valid message after garbage was lost")
        self.assertGreaterEqual(self.srv.bad_lines, 4)
        s.close()

    def test_reconnect_after_the_sender_disappears(self):
        s = self.connect(); s.sendall(sample(1) + b"\n")
        self.assertTrue(wait(lambda: self.srv.connected))
        s.close()
        self.assertTrue(wait(lambda: not self.srv.connected))
        s2 = self.connect(); s2.sendall(sample(2) + b"\n")
        self.assertTrue(wait(lambda: self.srv.connected))
        self.assertTrue(wait(lambda: (self.hub.snapshot() or {}).get("engine", {}).get("market", {}).get("seq") == 2))
        self.assertTrue(wait(lambda: self.hub.messages >= 2))
        s2.close()

    def test_runaway_sender_without_newlines_is_cut_off(self):
        s = self.connect()
        try:
            for _ in range(80):
                s.sendall(b"x" * 100_000)
        except OSError:
            pass
        self.assertTrue(wait(lambda: not self.srv.connected, 5))
        s.close()

    def test_a_malformed_report_never_replaces_the_good_one(self):
        s = self.connect(); s.sendall(sample(5) + b"\n")
        self.assertTrue(wait(lambda: self.hub.snapshot() is not None))
        s.sendall(json.dumps({"engine": {"pid": 1}}).encode() + b"\n")      # structurally incomplete
        self.assertTrue(wait(lambda: self.srv.bad_lines >= 1))
        snap = self.hub.snapshot()
        self.assertEqual(snap["engine"]["market"]["seq"], 5)               # still the good one, and still readable
        s.close()

    def test_truncated_final_message_is_ignored_on_disconnect(self):
        s = self.connect(); s.sendall(sample(3)[:20]); s.close()
        self.assertTrue(wait(lambda: not self.srv.connected))
        self.assertIsNone(self.hub.snapshot())

    def test_slow_reader_side_never_blocks_other_connections(self):
        # A connection that sends nothing must not stop a second connection from being served.
        idle = self.connect()
        s = self.connect(); s.sendall(sample(4) + b"\n")
        self.assertTrue(wait(lambda: self.hub.snapshot() is not None))
        idle.close(); s.close()


if __name__ == "__main__":
    unittest.main()
