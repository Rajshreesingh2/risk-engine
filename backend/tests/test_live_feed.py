"""Live crypto feed adapter (scripts/live_feed.py): message parsing, volatility estimate, websocket framing,
and the whole path from a local fake exchange to UDP multicast packets. No internet and no C++ build needed.
Run:  python3 -m unittest backend.tests.test_live_feed -v
"""
import importlib.util
import json
import math
import os
import random
import socket
import struct
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("live_feed", os.path.join(HERE, "..", "..", "scripts", "live_feed.py"))
lf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lf)


class Parsing(unittest.TestCase):
    def test_binance_trade(self):
        self.assertEqual(lf.parse_price("binance", '{"e":"trade","s":"BTCUSDT","p":"90123.45","q":"0.1"}'), 90123.45)

    def test_coinbase_ticker(self):
        self.assertEqual(lf.parse_price("coinbase", '{"type":"ticker","product_id":"ETH-USD","price":"3100.5"}'), 3100.5)

    def test_everything_else_is_ignored(self):
        for src, text in [("binance", "not json"), ("binance", "[]"), ("binance", '{"e":"depthUpdate"}'),
                          ("binance", '{"e":"trade","p":"abc"}'), ("binance", '{"e":"trade","p":"-5"}'),
                          ("binance", '{"e":"trade","p":"nan"}'), ("binance", '{"e":"trade","p":"inf"}'),
                          ("binance", '{"e":"trade"}'), ("coinbase", '{"type":"subscriptions"}'),
                          ("coinbase", '{"type":"ticker","price":"0"}'), ("coinbase", '{"type":"ticker","price":null}')]:
            self.assertIsNone(lf.parse_price(src, text), text)

    def test_subscribe(self):
        self.assertIsNone(lf.subscribe_message("binance", "btcusdt"))
        self.assertEqual(json.loads(lf.subscribe_message("coinbase", "BTC-USD"))["product_ids"], ["BTC-USD"])


class Packet(unittest.TestCase):
    def test_layout_matches_the_engine(self):
        data = lf.encode_packet(7, 40.5, 0.6, 0.05)
        self.assertEqual(len(data), 40)                      # static_assert(sizeof(Packet) == 40) in market.hpp
        magic, version, seq, spot, vol, rate = struct.unpack("=IIQddd", data)
        self.assertEqual((magic, version, seq, spot, vol, rate), (0x4B534952, 1, 7, 40.5, 0.6, 0.05))


class Volatility(unittest.TestCase):
    def feed(self, est, sigma_annual, seconds, start=1000.0):
        rng = random.Random(5)
        price, per_second = 100.0, sigma_annual / math.sqrt(lf.SECONDS_PER_YEAR)
        for s in range(seconds):
            price *= math.exp(rng.gauss(0, per_second))
            est.on_price(price, start + s + 0.5)
        return start + seconds

    def test_recovers_the_volatility_it_was_given(self):
        est = lf.VolEstimator(initial=0.6, halflife_s=3600, warmup=120, refresh_s=1)
        now = self.feed(est, 0.8, 7200)
        self.assertAlmostEqual(est.value(now), 0.8, delta=0.08)

    def test_many_trades_per_second_still_measures_one_second_returns(self):
        # A busy market: 50 trades a second.  Volatility of the one-second move must still be what was put in.
        est = lf.VolEstimator(initial=0.6, halflife_s=3600, warmup=120, refresh_s=1)
        rng, price, sigma = random.Random(9), 100.0, 0.8
        per_trade = sigma / math.sqrt(lf.SECONDS_PER_YEAR) / math.sqrt(50)
        for s in range(7200):
            for k in range(50):
                price *= math.exp(rng.gauss(0, per_trade))
                est.on_price(price, 1000.0 + s + k / 50)
        self.assertAlmostEqual(est.value(1000.0 + 7200), sigma, delta=0.08)

    def test_quiet_seconds_count_as_no_movement(self):
        est = lf.VolEstimator(initial=0.6, halflife_s=600, warmup=5, refresh_s=1)
        est.on_price(100.0, 1000.5)
        est.on_price(101.0, 1001.5)
        est.on_price(101.0, 1002.5)
        est.on_price(101.0, 1050.5)                           # 47 quiet seconds
        self.assertGreaterEqual(est.n, 45)

    def test_uses_the_initial_value_until_warm(self):
        est = lf.VolEstimator(initial=0.5, warmup=120, refresh_s=1)
        now = self.feed(est, 1.5, 60)
        self.assertEqual(est.value(now), 0.5)

    def test_published_value_changes_at_most_once_per_refresh(self):
        est = lf.VolEstimator(initial=0.5, warmup=10, refresh_s=60)
        now = self.feed(est, 0.9, 300)
        first = est.value(now)
        est.on_price(150.0, now + 1.5)                        # a big move
        est.on_price(100.0, now + 2.5)
        self.assertEqual(est.value(now + 10), first)          # inside the refresh window: unchanged
        self.assertNotEqual(est.value(now + 61), first)

    def test_clamped_and_rounded(self):
        est = lf.VolEstimator(initial=0.5, warmup=2, refresh_s=1, lo=0.05, hi=3.0)
        est.on_price(100, 1.5)
        est.on_price(300, 2.5)                                # absurd return
        est.on_price(100, 3.5)
        est.on_price(300, 4.5)
        v = est.value(10.0)
        self.assertLessEqual(v, 3.0)
        self.assertEqual(v, round(v, 2))


class Handshake(unittest.TestCase):
    def test_rfc6455_example_key(self):                       # the example in RFC 6455 section 1.3
        self.assertEqual(lf.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")


def text_frame(text: str) -> bytes:
    b = text.encode()
    if len(b) < 126:
        return bytes([0x81, len(b)]) + b
    return bytes([0x81, 126]) + struct.pack(">H", len(b)) + b


class FakeExchange(threading.Thread):
    """A small websocket server. `script(conn)` decides what to send after the handshake."""

    def __init__(self, script):
        super().__init__(daemon=True)
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.script, self.received, self.stop = script, [], threading.Event()
        self.start()

    def run(self):
        self.srv.settimeout(0.2)
        while not self.stop.is_set():
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                data = b""
                while b"\r\n\r\n" not in data:
                    data += conn.recv(4096)
                key = [l.split(b":", 1)[1].strip() for l in data.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
                conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                             b"Sec-WebSocket-Accept: " + lf.accept_key(key.decode()).encode() + b"\r\n\r\n")
                self.script(conn, self)
            except OSError:
                pass
            finally:
                conn.close()

    def close(self):
        self.stop.set()
        self.srv.close()


def next_text(ws):
    """recv_text returns None after a ping or pong; skip those."""
    while True:
        t = ws.recv_text()
        if t is not None:
            return t


class WebSocketClient(unittest.TestCase):
    def connect(self, script):
        ex = FakeExchange(script)
        self.addCleanup(ex.close)
        ws = lf.WebSocket(f"ws://127.0.0.1:{ex.port}/x", timeout=3)
        self.addCleanup(ws.sock.close)
        return ws

    def test_text_ping_fragments_and_long_frames(self):
        long_text = "x" * 300

        def script(conn, ex):
            conn.sendall(text_frame("one"))
            conn.sendall(bytes([0x89, 2]) + b"hi")                              # ping: the client must answer with a pong
            conn.sendall(bytes([0x01, 3]) + b"fra" + bytes([0x80, 3]) + b"gme")  # fragmented text, "fragme"
            conn.sendall(text_frame(long_text))                                  # 16-bit length
            conn.sendall(bytes([0x88, 0]))                                       # close
            time.sleep(0.3)
            ex.received.append(conn.recv(64))

        ex_ws = self.connect(script)
        self.assertEqual(next_text(ex_ws), "one")
        self.assertEqual(next_text(ex_ws), "fragme")
        self.assertEqual(next_text(ex_ws), long_text)
        with self.assertRaises(lf.WebSocketError):
            next_text(ex_ws)

    def test_pong_is_masked_and_echoes_the_ping(self):
        got = []

        def script(conn, ex):
            conn.sendall(bytes([0x89, 4]) + b"ping" + text_frame("after"))
            time.sleep(0.5)
            got.append(conn.recv(64))

        ws = self.connect(script)
        self.assertIsNone(ws.recv_text())                                        # the ping is answered and control returns
        self.assertEqual(ws.recv_text(), "after")
        time.sleep(0.6)
        frame = got[0]
        self.assertEqual(frame[0], 0x8A)                                         # pong
        self.assertTrue(frame[1] & 0x80)                                         # clients must mask
        mask, body = frame[2:6], frame[6:6 + (frame[1] & 0x7F)]
        self.assertEqual(bytes(b ^ mask[i % 4] for i, b in enumerate(body)), b"ping")

    def test_refuses_a_bad_accept_key(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)

        def bad():
            conn, _ = srv.accept()
            conn.recv(4096)
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         b"Sec-WebSocket-Accept: AAAA\r\n\r\n")
            conn.close()
        threading.Thread(target=bad, daemon=True).start()
        self.addCleanup(srv.close)
        with self.assertRaises(lf.WebSocketError):
            lf.WebSocket(f"ws://127.0.0.1:{srv.getsockname()[1]}/", timeout=3)

    def test_a_ping_in_the_middle_of_a_fragmented_message_does_not_lose_it(self):
        def script(conn, ex):
            conn.sendall(bytes([0x01, 3]) + b"fra" + bytes([0x89, 0]) + bytes([0x80, 3]) + b"gme")
            time.sleep(0.3)
        ws = self.connect(script)
        self.assertEqual(next_text(ws), "fragme")

    def test_refuses_an_oversized_frame(self):
        def script(conn, ex):
            conn.sendall(bytes([0x81, 127]) + struct.pack(">Q", 1 << 40))
            time.sleep(0.3)
        with self.assertRaises(lf.WebSocketError):
            next_text(self.connect(script))


class EndToEnd(unittest.TestCase):
    """Fake exchange -> adapter -> UDP multicast, read back the way the engine reads it."""

    PORT = 32411

    def receivers(self):
        socks = []
        for i, group in enumerate(("239.1.1.1", "239.1.1.2")):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((group, self.PORT + i))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(group) + socket.inet_aton("127.0.0.1"))
            s.settimeout(0.2)
            self.addCleanup(s.close)
            socks.append(s)
        return socks

    def collect(self, socks, seconds):
        out, end = [[], []], time.time() + seconds
        while time.time() < end:
            for i, s in enumerate(socks):
                try:
                    out[i].append(s.recv(2048))
                except socket.timeout:
                    pass
        return out

    def test_trades_become_identical_valid_packets_on_both_feeds_and_silence_is_not_filled_in(self):
        def script(conn, ex):
            price = 90000.0
            for i in range(200):                             # about 2 seconds of trades, then silence
                price += 1.0
                conn.sendall(text_frame(json.dumps({"e": "trade", "p": f"{price:.2f}"})))
                time.sleep(0.01)
            time.sleep(5)

        ex = FakeExchange(script)
        self.addCleanup(ex.close)
        socks = self.receivers()
        done = []
        t = threading.Thread(target=lambda: done.append(lf.main([
            "--url", f"ws://127.0.0.1:{ex.port}/", "--port", str(self.PORT), "--rebase", "40", "--rate", "0.04",
            "--stale-seconds", "1", "--max-rate", "50", "--max-seconds", "6"])), daemon=True)
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            t.start()
            early = self.collect(socks, 2.2)
            time.sleep(2.0)                                  # more than stale-seconds after the last trade
            for s in socks:                                  # discard what was already in flight
                s.settimeout(0.05)
                try:
                    while True:
                        s.recv(2048)
                except socket.timeout:
                    pass
            late = self.collect(socks, 1.5)
            t.join(timeout=8)
        a, b = early
        self.assertGreater(len(a), 20)
        n = min(len(a), len(b))                              # the two sockets are read in turn, so one may hold a packet more
        self.assertLessEqual(abs(len(a) - len(b)), 1)
        self.assertEqual(a[:n], b[:n])                       # same bytes, same sequence numbers on A and B
        seqs, spots = [], []
        for data in a:
            self.assertEqual(len(data), 40)
            magic, version, seq, spot, vol, rate = struct.unpack("=IIQddd", data)
            self.assertEqual((magic, version), (0x4B534952, 1))
            self.assertTrue(0 < vol < 5 and abs(rate - 0.04) < 1e-12 and spot > 0)
            seqs.append(seq)
            spots.append(spot)
        self.assertEqual(seqs, sorted(set(seqs)))            # strictly rising
        self.assertAlmostEqual(spots[0], 40.0, delta=0.01)   # rebased: first price maps to the level asked for
        self.assertEqual(late, [[], []])                     # no trades for a while: nothing sent

    def test_quiet_market_repeats_the_last_price_then_stops(self):
        self.PORT = 32421

        def script(conn, ex):
            conn.sendall(text_frame(json.dumps({"e": "trade", "p": "100.00"})))    # one trade, then nothing at all
            time.sleep(6)

        ex = FakeExchange(script)
        self.addCleanup(ex.close)
        socks = self.receivers()
        import contextlib
        import io
        buf = io.StringIO()
        t = threading.Thread(target=lambda: lf.main([
            "--url", f"ws://127.0.0.1:{ex.port}/", "--port", str(self.PORT), "--heartbeat-ms", "200",
            "--stale-seconds", "1.5", "--max-seconds", "6"]), daemon=True)
        with contextlib.redirect_stdout(buf):
            t.start()
            first = self.collect(socks, 1.3)                  # inside the stale window
            time.sleep(1.0)
            for s in socks:
                s.settimeout(0.05)
                try:
                    while True:
                        s.recv(2048)
                except socket.timeout:
                    pass
            later = self.collect(socks, 1.2)                  # well past it
            t.join(timeout=8)
        a, b = first
        self.assertGreaterEqual(len(a), 4)                    # the one trade plus repeats, so the feed never looks dead
        n = min(len(a), len(b))
        self.assertLessEqual(abs(len(a) - len(b)), 1)
        self.assertEqual(a[:n], b[:n])
        decoded = [struct.unpack("=IIQddd", d) for d in a]
        self.assertEqual({d[3] for d in decoded}, {100.0})    # the same real price every time
        seqs = [d[2] for d in decoded]
        self.assertEqual(seqs, sorted(set(seqs)))
        self.assertEqual(later, [[], []])                     # after the stale window: silence, nothing made up


if __name__ == "__main__":
    unittest.main()
