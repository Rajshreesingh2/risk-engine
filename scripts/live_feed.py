#!/usr/bin/env python3
"""Live crypto price feed for the risk engine (public data, no account, no API key).

Reads real trades for BTC or ETH from a public exchange websocket and sends them to the engine as the same
UDP multicast packets the simulator sends (feed A and feed B, identical sequence numbers). The engine and the
website do not change.  Standard library only.

    python3 scripts/live_feed.py --asset btc                       # Binance public stream
    python3 scripts/live_feed.py --asset eth --source coinbase
    python3 -m backend --no-sim                                    # the backend, without the simulator

What is real and what is not (the website says the same):
  * spot  - the last traded price from the exchange.  Real.
  * vol   - realised volatility estimated here from one-second returns (EWMA).  It is NOT an implied
            volatility and is not a market quote.  It is recomputed once a minute and rounded to 0.01 so the
            engine does not treat every tick as a volatility change (which would mark the risk stale).
  * rate  - a constant you pass with --rate.  Not a market quote.
  * Quiet market: the last traded price is repeated every --heartbeat-ms (new sequence number, same price), because the
            engine calls a feed silent after 500 ms.  Repeats stop after --stale-seconds without a trade; from then on
            nothing is sent and the engine reports a silent feed.  No price is ever made up.

Latency here is dominated by the internet and this Python process.  It says nothing about the engine.
The packet layout is host byte order, exactly as in include/market.hpp.
"""
import argparse
import base64
import hashlib
import json
import math
import os
import select
import socket
import ssl
import struct
import sys
import time
from urllib.parse import urlsplit

MAGIC, VERSION = 0x4B534952, 1                       # include/market.hpp
PACKET = struct.Struct("=IIQddd")                    # magic, version, seq, spot, vol, rate (host order, 40 bytes)
assert PACKET.size == 40
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
SECONDS_PER_YEAR = 365 * 24 * 3600                   # crypto trades around the clock

SOURCES = {
    "binance": {
        "url": "wss://stream.binance.com:9443/ws/{sym}@trade",
        "symbols": {"btc": "btcusdt", "eth": "ethusdt"},
    },
    "coinbase": {
        "url": "wss://ws-feed.exchange.coinbase.com",
        "symbols": {"btc": "BTC-USD", "eth": "ETH-USD"},
    },
}


# ---- price messages ----------------------------------------------------------------------------------------

def parse_price(source: str, text: str):
    """The traded price in one websocket text message, or None if the message is not a trade."""
    try:
        d = json.loads(text)
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    try:
        if source == "binance":
            if d.get("e") != "trade":
                return None
            price = float(d["p"])
        elif source == "coinbase":
            if d.get("type") != "ticker":
                return None
            price = float(d["price"])
        else:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return price if math.isfinite(price) and price > 0 else None


def subscribe_message(source: str, symbol: str):
    if source == "coinbase":
        return json.dumps({"type": "subscribe", "product_ids": [symbol], "channels": ["ticker"]})
    return None


# ---- volatility ---------------------------------------------------------------------------------------------

class VolEstimator:
    """EWMA of squared one-second log returns, annualised.  Published value changes at most once per refresh.

    A one-second return is last price of this second over last price of the previous second.  (Comparing
    consecutive trades instead would measure milliseconds of movement and badly understate volatility.)
    """

    def __init__(self, initial=0.6, halflife_s=600.0, warmup=120, refresh_s=60.0, lo=0.05, hi=3.0):
        self.initial, self.warmup, self.refresh_s, self.lo, self.hi = initial, warmup, refresh_s, lo, hi
        self.decay = 0.5 ** (1.0 / halflife_s)
        self.num = self.den = 0.0             # weighted sum of squared returns and of weights
        self.n = 0
        self.prev_close = None                # last price of the last completed second
        self.cur_last = None                  # latest price in the current second
        self.cur_second = None
        self.published = round(initial, 2)
        self.published_at = None

    def _add(self, ret: float) -> None:
        self.num = self.decay * self.num + ret * ret      # weights sum to den, so early samples are not over- or under-weighted
        self.den = self.decay * self.den + 1.0
        self.n += 1

    def on_price(self, price: float, now: float) -> None:
        sec = math.floor(now)
        if self.cur_second is None:
            self.cur_second, self.cur_last = sec, price
            return
        if sec > self.cur_second:                          # the current second is over: its close is cur_last
            if self.prev_close is not None:
                self._add(math.log(self.cur_last / self.prev_close))
            self.prev_close = self.cur_last
            for _ in range(min(sec - self.cur_second - 1, 3600)):   # seconds with no trade: price did not move
                self._add(0.0)
            self.cur_second = sec
        self.cur_last = price

    def value(self, now: float) -> float:
        if self.published_at is None or now - self.published_at >= self.refresh_s:
            if self.n >= self.warmup:
                v = math.sqrt(self.num / self.den * SECONDS_PER_YEAR)
                self.published = round(min(self.hi, max(self.lo, v)), 2)
            self.published_at = now
        return self.published


# ---- minimal websocket client (RFC 6455) --------------------------------------------------------------------

def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


class WebSocketError(Exception):
    pass


class WebSocket:
    MAX_MESSAGE = 1 << 20

    def __init__(self, url: str, timeout=10.0):
        u = urlsplit(url)
        if u.scheme not in ("ws", "wss") or not u.hostname:
            raise WebSocketError(f"not a websocket URL: {url}")
        port = u.port or (443 if u.scheme == "wss" else 80)
        raw = socket.create_connection((u.hostname, port), timeout=timeout)
        if u.scheme == "wss":
            raw = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname)
        self.sock = raw
        self.buf = b""
        self._partial = None                                   # a fragmented message in progress
        try:
            self._handshake(u)
        except BaseException:
            raw.close()
            raise

    def _handshake(self, u) -> None:
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        host = u.hostname if u.port is None else f"{u.hostname}:{u.port}"
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = self._read_until(b"\r\n\r\n", 16384)
        lines = head.decode("latin-1").split("\r\n")
        if not lines[0].split(" ")[1:2] == ["101"]:
            raise WebSocketError("server refused the websocket upgrade: " + lines[0])
        headers = {l.split(":", 1)[0].strip().lower(): l.split(":", 1)[1].strip() for l in lines[1:] if ":" in l}
        if headers.get("sec-websocket-accept") != accept_key(key):
            raise WebSocketError("bad Sec-WebSocket-Accept from server")

    def _read_until(self, marker: bytes, limit: int) -> bytes:
        while marker not in self.buf:
            if len(self.buf) > limit:
                raise WebSocketError("response too large")
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WebSocketError("connection closed during handshake")
            self.buf += chunk
        i = self.buf.index(marker) + len(marker)
        head, self.buf = self.buf[:i], self.buf[i:]
        return head

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WebSocketError("connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)                                   # clients must mask
        n = len(payload)
        head = bytes([0x80 | opcode])
        head += bytes([0x80 | n]) if n < 126 else b"\x80\x7e" + struct.pack(">H", n) if n < 65536 else b"\x80\x7f" + struct.pack(">Q", n)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode())

    def recv_text(self):
        """The next complete text message, or None if the frame was a ping or pong (answered here).
        Returning on control frames lets the caller keep sending while the exchange is quiet.
        Raises on close or a protocol violation."""
        while True:
            b1, b2 = self._read(2)
            fin, opcode = bool(b1 & 0x80), b1 & 0x0F
            if b1 & 0x70:
                raise WebSocketError("unexpected reserved bits")
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if n > self.MAX_MESSAGE:
                raise WebSocketError("frame too large")
            mask = self._read(4) if b2 & 0x80 else None
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:                                  # ping: answer with the same bytes
                self._send_frame(0xA, payload)
                return None
            elif opcode == 0xA:
                return None
            elif opcode == 0x8:
                raise WebSocketError("server closed the connection")
            elif opcode in (0x1, 0x0):
                if opcode == 0x1:
                    self._partial = payload
                elif self._partial is None:
                    raise WebSocketError("continuation without a start")
                else:
                    self._partial += payload
                if len(self._partial) > self.MAX_MESSAGE:
                    raise WebSocketError("message too large")
                if fin:
                    message, self._partial = self._partial, None
                    return message.decode("utf-8", "replace")
            else:
                raise WebSocketError(f"unsupported opcode {opcode}")

    def settimeout(self, t) -> None:
        self.sock.settimeout(t)

    def readable(self, wait: float) -> bool:
        """True if a message may be waiting.  Waits at most `wait` seconds and never reads, so a frame is never cut in half."""
        if self.buf:
            return True
        if isinstance(self.sock, ssl.SSLSocket) and self.sock.pending():
            return True
        return bool(select.select([self.sock], [], [], wait)[0])

    def close(self) -> None:
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        self.sock.close()


# ---- UDP output ---------------------------------------------------------------------------------------------

def encode_packet(seq: int, spot: float, vol: float, rate: float) -> bytes:
    return PACKET.pack(MAGIC, VERSION, seq, spot, vol, rate)


class Sender:
    def __init__(self, group_a, group_b, port, iface):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(iface))
        self.to = [(group_a, port), (group_b, port + 1)]       # feed A on port, feed B on port + 1, as build/sim does
        self.sent = self.errors = 0

    def send(self, data: bytes) -> None:
        for dest in self.to:
            try:
                self.sock.sendto(data, dest)
                self.sent += 1
            except OSError:
                self.errors += 1


# ---- main loop ----------------------------------------------------------------------------------------------

def status_line(**kv) -> None:
    print(json.dumps({"live_feed": kv}), flush=True)


def run(args) -> int:
    src = SOURCES[args.source]
    symbol = src["symbols"][args.asset]
    url = args.url or src["url"].format(sym=symbol)
    sender = Sender(args.group, args.group_b, args.port, args.iface)
    try:
        return stream(args, symbol, url, sender)
    finally:
        sender.sock.close()


def stream(args, symbol: str, url: str, sender: Sender) -> int:
    vol = VolEstimator(initial=args.vol_init)
    seq = int(time.time() * 1000)                              # keeps rising across restarts; the engine drops old numbers
    factor = None                                              # set from the first price when --rebase is used
    last_price = last_trade = latest = None
    pending = False                                            # a trade arrived that has not been sent yet
    heartbeat_s = args.heartbeat_ms / 1000.0
    heartbeats = 0
    last_send = last_status = 0.0
    reconnects = trades = 0
    started, backoff, min_gap = time.time(), 1.0, 1.0 / args.max_rate
    while True:
        ws = None
        try:
            status_line(event="connecting", source=args.source, symbol=symbol, url=url)
            ws = WebSocket(url)
            msg = subscribe_message(args.source, symbol)
            if msg:
                ws.send_text(msg)
            ws.settimeout(10.0)                                # a half-received frame that stalls this long means a dead connection
            backoff, silent_since = 1.0, time.time()
            status_line(event="connected")
            while True:
                now = time.time()
                if args.max_seconds and now - started > args.max_seconds:
                    return 0
                text = ws.recv_text() if ws.readable(0.02) else None
                if text is not None:
                    silent_since = now
                    price = parse_price(args.source, text)
                    if price is not None:
                        trades += 1
                        last_trade, last_price = now, price
                        vol.on_price(price, now)
                        if args.rebase and factor is None:
                            factor = args.rebase / price      # fixed for the whole run
                        latest, pending = price * (factor or 1.0), True
                elif now - silent_since > args.reconnect_after:
                    raise WebSocketError(f"no data for {args.reconnect_after:g} s")
                fresh = last_trade is not None and now - last_trade <= args.stale_seconds
                due = (pending and now - last_send >= min_gap) or (heartbeat_s > 0 and now - last_send >= heartbeat_s)
                if latest is not None and fresh and due:
                    seq += 1
                    heartbeats += 0 if pending else 1          # nothing new to say: this repeats the last traded price
                    sender.send(encode_packet(seq, latest, vol.value(now), args.rate))
                    pending, last_send = False, now
                if now - last_status >= 2.0:
                    status_line(event="status", source=args.source, symbol=symbol, last_price=last_price,
                                sent_spot=None if last_price is None else last_price * (factor or 1.0),
                                vol=vol.published, rate=args.rate, trades=trades, packets=sender.sent // 2,
                                send_errors=sender.errors, repeats=heartbeats, reconnects=reconnects,
                                trade_age_s=None if last_trade is None else round(now - last_trade, 1),
                                rebased=bool(args.rebase), feed_fresh=fresh)
                    last_status = now
        except (OSError, WebSocketError) as e:
            reconnects += 1
            status_line(event="disconnected", error=str(e), retry_in_s=backoff)
            time.sleep(backoff)
            backoff = min(30.0, backoff * 2)
        finally:
            if ws is not None:
                ws.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--asset", choices=["btc", "eth"], default="btc")
    ap.add_argument("--source", choices=sorted(SOURCES), default="binance")
    ap.add_argument("--url", help="override the websocket URL (ws:// or wss://), mostly for tests")
    ap.add_argument("--rate", type=float, default=0.05, help="risk-free rate sent to the engine; a constant you choose (default 0.05)")
    ap.add_argument("--vol-init", type=float, default=0.6, help="volatility used until %d seconds of trades have been seen (default 0.6)" % 120)
    ap.add_argument("--max-rate", type=float, default=20.0, help="at most this many updates per second; the latest price wins (default 20)")
    ap.add_argument("--heartbeat-ms", type=float, default=250.0,
                    help="while the last trade is still fresh, repeat the last traded price this often when the market is quiet, so the "
                         "engine (which calls a feed silent after 500 ms) can tell a quiet market from a dead feed; 0 turns it off (default 250)")
    ap.add_argument("--stale-seconds", type=float, default=5.0, help="send nothing if the last trade is older than this (default 5)")
    ap.add_argument("--reconnect-after", type=float, default=15.0, help="reconnect if the server sends nothing for this long (default 15)")
    ap.add_argument("--rebase", type=float, default=0.0, metavar="LEVEL",
                    help="send price*LEVEL/first_price instead of the raw price, so the engine's default book "
                         "(strike 40) is at the money; e.g. --rebase 40.  Off by default.")
    ap.add_argument("--group", default="239.1.1.1")
    ap.add_argument("--group-b", default="239.1.1.2")
    ap.add_argument("--port", type=int, default=30001, help="feed A port; feed B uses port + 1 (default 30001, the backend's default)")
    ap.add_argument("--iface", default="127.0.0.1")
    ap.add_argument("--max-seconds", type=float, default=0, help="stop after this many seconds (0 = run until stopped)")
    args = ap.parse_args(argv)
    if not (-0.5 < args.rate < 0.5):
        ap.error("--rate must be between -0.5 and 0.5")
    if not (0.01 <= args.vol_init <= 2.0):
        ap.error("--vol-init must be between 0.01 and 2")
    if not (args.heartbeat_ms == 0 or 20 <= args.heartbeat_ms <= 450):
        ap.error("--heartbeat-ms must be 0 (off) or between 20 and 450; the engine calls a feed silent after 500")
    if not (0 < args.max_rate <= 1000):
        ap.error("--max-rate must be between 0 and 1000")
    if not (1 <= args.port <= 65534):
        ap.error("--port must be between 1 and 65534")
    try:
        return run(args)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
