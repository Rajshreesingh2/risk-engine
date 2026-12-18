"""Receives the engine's JSON telemetry, keeps history, and derives throughput and windowed latency percentiles.

The browser never sees the engine's shared memory. It sees what this module derives from the engine's own report.
"""
from __future__ import annotations

import collections
import json
import os
import socket
import threading
import time

HIST_NAMES = ("kernel", "rx", "fast", "full", "publish")
WINDOW_S = 10.0


def bucket_width(lower: float) -> float:
    """Width of the engine's histogram bucket that starts at `lower` ns (8 sub-buckets per power of two)."""
    if lower < 8:
        return 1.0
    return float(2 ** (int(lower).bit_length() - 4))


def percentile(buckets: dict[float, int], q: float):
    """q-th percentile in ns from {bucket lower bound: count}; the bucket midpoint, so at most 6.25% off."""
    total = sum(buckets.values())
    if total <= 0:
        return None
    target = q * total
    seen = 0
    for lower in sorted(buckets):
        seen += buckets[lower]
        if seen >= target:
            return lower + bucket_width(lower) / 2
    return None


def diff_hist(new: dict, old: dict | None) -> dict[float, int]:
    out = {float(lo): int(c) for lo, c in new["b"]}
    if old:
        for lo, c in old["b"]:
            out[float(lo)] = out.get(float(lo), 0) - int(c)
    return {k: v for k, v in out.items() if v > 0}


class Hub:
    def __init__(self, history_len: int = 1800):
        self.lock = threading.Lock()
        self.latest: dict | None = None
        self.latest_at = 0.0
        self.pid = None
        self.snaps: collections.deque = collections.deque()      # (t, engine dict) for windowed math
        self.history: collections.deque = collections.deque(maxlen=history_len)
        self.subscribers: set = set()
        self.messages = 0

    # ---- ingestion -------------------------------------------------
    def ingest(self, engine: dict) -> None:
        """Accept one engine report. A report with missing or malformed parts is rejected (ValueError) before any state changes,
        so one bad message can never poison the status endpoint or the live stream."""
        if not isinstance(engine, dict):
            raise ValueError("engine report must be an object")
        now = time.time()
        with self.lock:
            new_process = engine.get("pid") != self.pid
            snaps = collections.deque() if new_process else collections.deque(self.snaps)
            snaps.append((now, engine))
            while len(snaps) > 2 and now - snaps[1][0] > WINDOW_S + 2:
                snaps.popleft()
            try:
                derived = self._derive(now, snaps)
                point = self._point(now, engine, derived)
            except (KeyError, TypeError, AttributeError, ValueError, ZeroDivisionError, IndexError) as exc:
                raise ValueError(f"malformed engine report: {exc!r}") from exc
            if new_process:                                        # new engine process: counters restarted
                self.pid = engine.get("pid")
                self.history.append(None)                          # a gap in every chart
            self.snaps = snaps
            self.latest, self.latest_at = engine, now
            self.messages += 1
            self.history.append(point)
            payload = {"engine": engine, "derived": derived}
            subs = list(self.subscribers)
        for q in subs:
            try:
                q.put_nowait(payload)
            except Exception:
                pass

    def _derive(self, now: float, snaps=None) -> dict:
        snaps = self.snaps if snaps is None else snaps
        t1, e1 = snaps[-1]
        base_t, base = snaps[0]
        for t, e in snaps:                                    # oldest snapshot still inside the window
            if now - t <= WINDOW_S:
                base_t, base = t, e
                break
        dt = max(t1 - base_t, 1e-9)
        have_window = t1 - base_t >= 0.4
        tput = None
        lat: dict = {}
        if have_window:
            rate = lambda a, b: max(0.0, (a - b) / dt)
            fa, fb = e1["feeds"], base["feeds"]
            tput = {
                "ticks_per_s": rate(e1["counters"]["published"], base["counters"]["published"]),
                "packets_per_s": rate(fa["a"]["packets"] + fa["b"]["packets"], fb["a"]["packets"] + fb["b"]["packets"]),
                "repricings_per_s": rate(e1["counters"]["repriced"], base["counters"]["repriced"]),
                "window_s": dt,
            }
        for name in HIST_NAMES:
            h1 = e1["hist"][name]
            w = diff_hist(h1, base["hist"][name]) if have_window else {}
            lat[name] = {
                "count": sum(w.values()),
                "p50_us": _us(percentile(w, 0.5)), "p99_us": _us(percentile(w, 0.99)),
                "p999_us": _us(percentile(w, 0.999)),
                "max_us_since_start": h1["max_ns"] / 1e3,
                "total_count": h1["count"],
                "mean_us_since_start": (h1["sum_ns"] / h1["count"] / 1e3) if h1["count"] else None,
                "buckets": [[lo / 1e3, c] for lo, c in sorted(w.items())],
                "bucket_widths_us": [bucket_width(lo) / 1e3 for lo, _ in sorted(w.items())],
            }
        return {"throughput": tput, "latency": lat, "window_s": WINDOW_S}

    @staticmethod
    def _point(now: float, e: dict, d: dict) -> dict:
        r = e.get("risk") or {}
        return {
            "t": now * 1000, "spot": e["market"]["spot"], "vol": e["market"]["vol"], "rate": e["market"]["rate"],
            "price": r.get("price"), "delta": r.get("delta"), "gamma": r.get("gamma"),
            "reliable": r.get("reliable"), "move_pct": r.get("move_pct"), "lag": r.get("version_lag"),
            "ticks_per_s": (d["throughput"] or {}).get("ticks_per_s"),
            "fast_p99_us": d["latency"]["fast"]["p99_us"],
            "cpu_pct": e["process"]["cpu_pct"], "rss_mb": e["process"]["rss_mb"],
        }

    # ---- queries ---------------------------------------------------
    def snapshot(self) -> dict | None:
        with self.lock:
            if self.latest is None:
                return None
            return {"engine": self.latest, "derived": self._derive(time.time()) if len(self.snaps) else None,
                    "age_s": time.time() - self.latest_at}

    def age(self) -> float | None:
        with self.lock:
            return None if self.latest is None else time.time() - self.latest_at

    def reset(self) -> None:
        with self.lock:
            self.latest, self.pid = None, None
            self.snaps.clear()

    def recent(self, seconds: float) -> list:
        cutoff = (time.time() - seconds) * 1000
        with self.lock:
            return [p for p in self.history if p is None or p["t"] >= cutoff]

    def subscribe(self):
        import queue
        q = queue.Queue(maxsize=8)
        with self.lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q) -> None:
        with self.lock:
            self.subscribers.discard(q)


def _us(ns):
    return None if ns is None else ns / 1e3


class TelemetryServer:
    """Unix-domain socket the engine connects to. One JSON object per line; a bad line is counted and skipped."""

    def __init__(self, path: str, hub: Hub):
        self.path, self.hub = path, hub
        self.bad_lines = 0
        self.connected = False
        self._stop = threading.Event()
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        os.chmod(path, 0o600)
        self.sock.listen(4)
        self.sock.settimeout(0.5)

    def start(self) -> None:
        threading.Thread(target=self._accept, daemon=True, name="telemetry-accept").start()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._read, args=(conn,), daemon=True, name="telemetry-read").start()

    def _read(self, conn: socket.socket) -> None:
        self.connected = True
        buf = b""
        try:
            with conn:
                while not self._stop.is_set():
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > 4_000_000:                       # a runaway sender must not eat memory
                        break
                    *lines, buf = buf.split(b"\n")
                    for line in lines:
                        try:
                            self.hub.ingest(json.loads(line)["engine"])
                        except (ValueError, KeyError, TypeError, AttributeError):
                            self.bad_lines += 1
        except OSError:
            pass
        finally:
            self.connected = False

    def close(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
            os.unlink(self.path)
        except OSError:
            pass
