"""HTTP API and static file server. Python standard library only; listens on the loopback interface.

There is no authentication, so it refuses to bind anywhere but localhost. Browsers are kept honest by checking the
Host header (DNS rebinding) and the Origin header and content type of every request that changes something.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import queue
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import security, validate
from .jobs import Busy, Jobs
from .manager import Manager
from .telemetry import Hub, TelemetryServer

MAX_BODY = 16 * 1024
MAX_STREAMS = 32
STREAMS_PER_IP = 4
STARTED = time.time()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class App:
    def __init__(self, args, settings: security.Settings):
        self.args = args
        self.settings = settings
        self.limiter = security.RateLimiter()
        self.stream_ips: dict[str, int] = {}
        self.last_reprice = 0.0
        self.tmp = tempfile.mkdtemp(prefix="risk-engine-")
        self.hub = Hub()
        self.telemetry = TelemetryServer(os.path.join(self.tmp, "telemetry.sock"), self.hub)
        self.manager = Manager(args.build, self.telemetry.path, self.hub, use_sim=not args.no_sim, instance=args.instance, feed_port=args.feed_port)
        self.jobs = Jobs(args.build, engine_running=lambda: self.manager.engine.alive())
        self.web = args.web
        self.streams = 0
        self.streams_lock = threading.Lock()
        self.allowed_hosts = settings.hosts()
        self.allowed_origins = settings.origins()

    def close(self) -> None:
        self.manager.shutdown()
        self.telemetry.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "risk-engine-backend"
    app: App
    timeout = 30                                                     # a client that stalls mid-request is dropped
    _status = 0
    role = "viewer"
    ip = "-"

    def send_response(self, code, message=None):
        self._status = code
        super().send_response(code, message)

    def log_message(self, fmt, *a):                                   # replaced by access_log below
        pass

    def access_log(self, method: str, path: str, started: float) -> None:
        if not self.app.settings.log_json or path in ("/healthz", "/readyz", "/api/health"):
            return
        print(json.dumps({"ts": round(time.time(), 3), "ip": self.ip, "role": self.role, "method": method, "path": path,
                          "status": self._status, "ms": round((time.time() - started) * 1000, 1)}), file=sys.stderr, flush=True)

    # ---- plumbing -------------------------------------------------------
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in security.SECURITY_HEADERS.items():
            self.send_header(k, v)
        if self.app.settings.exposed:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200, extra: dict | None = None) -> None:
        body = json.dumps(obj, allow_nan=False, default=_clean).encode()
        self._send(code, body, "application/json", {"Cache-Control": "no-store", **(extra or {})})

    def _error(self, code: int, kind: str, message: str) -> None:
        self._json({"ok": False, "error": {"kind": kind, "message": message}}, code)

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in self.app.allowed_hosts

    def _body(self):
        if "application/json" not in self.headers.get("Content-Type", ""):
            raise validate.ValidationError("Content-Type must be application/json")
        origin = self.headers.get("Origin")
        if origin and origin not in self.app.allowed_origins:
            raise PermissionError("cross-origin request refused")
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise validate.ValidationError("bad Content-Length")
        if n < 0 or n > MAX_BODY:
            raise validate.ValidationError(f"body must be at most {MAX_BODY} bytes")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw)
        except ValueError:
            raise validate.ValidationError("body is not valid JSON")

    def _auth(self) -> str:
        st = self.app.settings
        if not st.auth_required:
            return "admin"                                           # local development: no token configured
        header = self.headers.get("Authorization", "")
        presented = header[7:] if header.startswith("Bearer ") else None
        if presented is None:
            return "viewer"
        ok, wait = self.app.limiter.allow(f"auth-fail:{self.ip}", 10, 60) if not security.token_ok(st, presented) else (True, 0)
        if not security.token_ok(st, presented):
            if not ok:
                raise RateLimited(wait)
            return "viewer"
        return "admin"

    def _dispatch(self, method: str) -> None:
        started = time.time()
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        try:
            self.ip = security.client_ip(self.app.settings, self.client_address[0], self.headers.get("X-Forwarded-For"))
            if not self._host_ok():
                return self._error(403, "forbidden", "unexpected Host header")
            if path in ("/healthz", "/readyz"):
                return self.healthz(path)
            self.role = self._auth()
            if path.startswith("/api/"):
                entry = ROUTES.get((method, path)) or _dynamic(method, path)
                if entry is None:
                    known = any(p == path for (_, p) in ROUTES)
                    return self._error(405 if known else 404, "not_found", "no such endpoint")
                handler, need = entry
                if need == "admin" and self.role != "admin":
                    return self._error(401 if self.app.settings.auth_required else 403, "unauthorized",
                                       "this action needs the admin token")
                if need == "sim" and self.role != "admin" and not self.app.settings.public_sim:
                    return self._error(401, "unauthorized", "simulator controls need the admin token on this deployment")
                if method != "GET" or path == "/api/stream":
                    limit = (30, 60) if method != "GET" else (20, 60)
                    ok, wait = self.app.limiter.allow(f"{'w' if method != 'GET' else 's'}:{self.ip}", *limit)
                    if not ok and self.role != "admin":
                        raise RateLimited(wait)
                elif self.role != "admin":
                    ok, wait = self.app.limiter.allow(f"r:{self.ip}", 600, 60)
                    if not ok:
                        raise RateLimited(wait)
                return handler(self, query, path)
            if method != "GET":
                return self._error(405, "method_not_allowed", "GET only")
            return self._static(path)
        except validate.ValidationError as e:
            self._error(400, "invalid_input", str(e))
        except PermissionError as e:
            self._error(403, "forbidden", str(e))
        except RateLimited as e:
            self._json({"ok": False, "error": {"kind": "rate_limited", "message": f"too many requests; try again in {e.wait:.0f} s"}}, 429,
                       {"Retry-After": str(max(1, int(e.wait + 0.99)))})
        except Busy as e:
            self._error(409, "busy", str(e))
        except FileNotFoundError as e:
            self._error(503, "unavailable", str(e))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as e:                                       # never leak a traceback to the browser
            print(json.dumps({"level": "error", "path": path, "error": repr(e)}), file=sys.stderr, flush=True)
            self._error(500, "internal", "internal error; see the backend log")
        finally:
            self.access_log(method, path, started)

    def do_GET(self): self._dispatch("GET")
    def do_POST(self): self._dispatch("POST")
    def do_PUT(self): self._dispatch("PUT")

    # ---- static files -------------------------------------------------------
    def _static(self, path: str) -> None:
        web = os.path.realpath(self.app.web)
        if not os.path.isfile(os.path.join(web, "index.html")):
            msg = ("The website has not been built yet.\n\nRun:  cd web && npm install && npm run build\n"
                   "or start the Vite dev server with:  cd web && npm run dev\n\nThe API is available at /api/status.\n")
            return self._send(200, msg.encode(), "text/plain; charset=utf-8")
        rel = os.path.normpath(path.lstrip("/")) if path != "/" else "index.html"
        full = os.path.realpath(os.path.join(web, rel))
        if not full.startswith(web + os.sep) or not os.path.isfile(full):
            if os.path.splitext(rel)[1]:                              # a missing asset is a real 404
                return self._error(404, "not_found", "no such file")
            full = os.path.join(web, "index.html")                    # client-side route
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            data = f.read()
        cache = "no-cache" if full.endswith("index.html") else "public, max-age=31536000, immutable"
        self._send(200, data, ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""), {"Cache-Control": cache})

    # ---- endpoints -------------------------------------------------------------
    def status(self, q, p): self._json(self.app.manager.status())

    def health(self, q, p): self.healthz("/healthz")

    def healthz(self, path: str) -> None:
        """/healthz: the web service is up (always 200 while this process answers). /readyz: 200 only while the engine reports."""
        m = self.app.manager
        conn = m.connection()
        ready = conn["state"] == "connected"
        body = {"ok": True, "ready": ready, "engine": conn["state"], "binaries": m.binaries_ok,
                "uptime_s": round(time.time() - STARTED, 1), "source": m.source()["kind"]}
        self._json(body, 200 if (path != "/readyz" or ready) else 503)

    def session(self, q, p):
        st = self.app.settings
        self._json({"role": self.role, "auth_required": st.auth_required, "public": st.exposed,
                    "sim_controls": self.role == "admin" or st.public_sim,
                    "viewer_caps": security.VIEWER_CAPS if st.auth_required else None})

    def login(self, q, p):
        body = self._body()
        token = body.get("token") if isinstance(body, dict) else None
        st = self.app.settings
        if not st.auth_required:
            return self._json({"ok": True, "role": "admin"})
        ok, wait = self.app.limiter.allow(f"login:{self.ip}", 10, 60)
        if not ok:
            raise RateLimited(wait)
        if not isinstance(token, str) or not security.token_ok(st, token):
            return self._error(401, "unauthorized", "that token is not valid")
        self._json({"ok": True, "role": "admin"})

    def reprice(self, q, p):
        self._body()
        now = time.time()
        with self.app.streams_lock:
            if now - self.app.last_reprice < 2.0:                      # one manual repricing every two seconds, for everyone
                raise RateLimited(2.0 - (now - self.app.last_reprice))
            self.app.last_reprice = now
        result = self.app.manager.reprice_now()
        self._json(result, 200 if result["ok"] else 409)

    def scenario(self, q, p):
        params = validate.job_params(self._body(), validate.SCEN_FIELDS)
        status = self.app.manager.status()
        e = status["engine"]
        if not e:
            raise validate.ValidationError("the engine is not reporting, so there is no current market to stress")
        book = ",".join(f"{b['strike']!r}:{b['quantity']!r}" for b in e["config"]["book"])
        base = {"spot": float(e["market"]["spot"]), "vol": float(e["market"]["vol"]), "rate": float(e["market"]["rate"])}
        job = self.app.jobs.submit("scenario", {**base, **params}, timeout=self._job_timeout(), extra=[f"book={book}"])
        self._json({"ok": True, "job": _public(job)}, 202)

    def _job_timeout(self) -> float:
        return 300.0 if self.role == "admin" else 60.0

    def history(self, q, p):
        try:
            seconds = float(q.get("seconds", ["300"])[0])
        except ValueError:
            raise validate.ValidationError("seconds must be a number")
        if not 1 <= seconds <= 3600:
            raise validate.ValidationError("seconds must be between 1 and 3600")
        self._json({"points": self.app.hub.recent(seconds)})

    def logs(self, q, p):
        try:
            n = max(1, min(400, int(q.get("n", ["100"])[0])))
        except ValueError:
            raise validate.ValidationError("n must be a whole number")
        self._json({"lines": list(self.app.manager.logs)[-n:]})

    def get_config(self, q, p):
        self._json({"config": self.app.manager.cfg, "limits": {
            "engine": {k: {"min": lo, "max": hi, "integer": i} for k, (lo, hi, i, _) in validate.ENGINE_FIELDS.items()},
            "sim": {k: {"min": lo, "max": hi, "integer": i} for k, (lo, hi, i, _) in validate.SIM_FIELDS.items()},
            "price": {k: {"min": lo, "max": hi, "integer": i} for k, (lo, hi, i) in validate.PRICE_FIELDS.items()},
            "defaults": validate.default_config()}})

    def put_config(self, q, p):
        result = self.app.manager.apply_config(self._body())
        self._json(result, 200 if result["ok"] else 409)

    def engine_action(self, q, p):
        self._body()
        result = self.app.manager.engine_action(p.rsplit("/", 1)[1])
        self._json(result, 200 if result["ok"] else 409)

    def sim_command(self, q, p):
        b = self._body()
        cmd = b.get("cmd") if isinstance(b, dict) else None
        if cmd in ("pause", "resume", "reset"):
            line = cmd
        elif cmd == "feed":
            if b.get("feed") not in ("a", "b") or not isinstance(b.get("on"), bool):
                raise validate.ValidationError("feed needs feed 'a' or 'b' and on true or false")
            line = f"feed {b['feed']} {'on' if b['on'] else 'off'}"
        elif cmd == "jump":
            line = f"jump {validate.number(b, 'pct', -20, 20)!r}"
        else:
            raise validate.ValidationError("cmd must be pause, resume, reset, feed or jump")
        ack = self.app.manager.sim_command(line)
        self._json({"ok": bool(ack.get("ok")), "error": ack.get("error")}, 200 if ack.get("ok") else 409)

    def submit(self, kind: str, table: dict):
        params = validate.job_params(self._body(), table)
        if self.role != "admin":
            problem = security.apply_caps(params, security.VIEWER_CAPS)
            if problem:
                raise validate.ValidationError(problem)
        job = self.app.jobs.submit(kind, params, timeout=self._job_timeout())
        self._json({"ok": True, "job": _public(job)}, 202)

    def price(self, q, p): self.submit("run", validate.PRICE_FIELDS)

    def sensitivity(self, q, p): self.submit("sensitivity", validate.SENS_FIELDS)

    def job(self, q, p):
        j = self.app.jobs.get(p.rsplit("/", 1)[1])
        if j is None:
            return self._error(404, "not_found", "no such job (the backend keeps the last 30)")
        self._json({"ok": True, "job": _public(j)})

    def stream(self, q, p):
        app = self.app
        with app.streams_lock:
            if app.streams >= MAX_STREAMS or app.stream_ips.get(self.ip, 0) >= STREAMS_PER_IP:
                return self._error(429, "too_many", "too many open streams")
            app.streams += 1
            app.stream_ips[self.ip] = app.stream_ips.get(self.ip, 0) + 1
        sub = app.hub.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            last = 0.0
            while True:
                try:
                    sub.get(timeout=1.0)
                except queue.Empty:
                    pass
                now = time.time()
                if now - last < 0.2:                                  # at most five updates a second
                    continue
                last = now
                data = json.dumps(app.manager.status(), allow_nan=False, default=_clean)
                self.wfile.write(f"event: state\ndata: {data}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            app.hub.unsubscribe(sub)
            with app.streams_lock:
                app.streams -= 1
                app.stream_ips[self.ip] = max(0, app.stream_ips.get(self.ip, 1) - 1)


def _public(job: dict) -> dict:
    return {k: v for k, v in job.items() if k != "extra"}


class RateLimited(Exception):
    def __init__(self, wait: float):
        super().__init__(wait)
        self.wait = wait


def _clean(o):
    raise TypeError(f"not serialisable: {type(o)}")


# (handler, who may call it): "viewer" = anyone, "admin" = token holder, "sim" = admin unless RISK_PUBLIC_SIM is set.
ROUTES = {
    ("GET", "/api/health"): (Handler.health, "viewer"), ("GET", "/api/status"): (Handler.status, "viewer"),
    ("GET", "/api/stream"): (Handler.stream, "viewer"), ("GET", "/api/history"): (Handler.history, "viewer"),
    ("GET", "/api/session"): (Handler.session, "viewer"), ("POST", "/api/login"): (Handler.login, "viewer"),
    ("GET", "/api/logs"): (Handler.logs, "admin"), ("GET", "/api/config"): (Handler.get_config, "viewer"),
    ("PUT", "/api/config"): (Handler.put_config, "admin"), ("POST", "/api/sim/command"): (Handler.sim_command, "sim"),
    ("POST", "/api/price"): (Handler.price, "viewer"), ("POST", "/api/sensitivity"): (Handler.sensitivity, "viewer"),
    ("POST", "/api/scenario"): (Handler.scenario, "viewer"), ("POST", "/api/engine/reprice"): (Handler.reprice, "viewer"),
    ("POST", "/api/engine/start"): (Handler.engine_action, "admin"), ("POST", "/api/engine/stop"): (Handler.engine_action, "admin"),
    ("POST", "/api/engine/restart"): (Handler.engine_action, "admin"),
}


def _dynamic(method: str, path: str):
    if method == "GET" and re.fullmatch(r"/api/jobs/[0-9a-f]{12}", path):
        return Handler.job, "viewer"
    return None


def non_finite_to_null(obj):                                          # json.dumps(allow_nan=False) must never see NaN
    if isinstance(obj, float) and obj != obj:
        return None
    return obj


class BoundedServer(ThreadingHTTPServer):
    """Refuses new connections (503) beyond a fixed number instead of starting unlimited threads."""
    daemon_threads = True

    def __init__(self, addr, handler, limit: int):
        super().__init__(addr, handler)
        self.slots = threading.BoundedSemaphore(limit)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\nRetry-After: 2\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m backend", description="Backend for the risk engine website")
    ap.add_argument("--port", type=int, default=None, help="default: $PORT, else 8080")
    ap.add_argument("--host", default="127.0.0.1", help="address to listen on (default loopback; see docs/DEPLOYMENT.md before changing)")
    ap.add_argument("--build", default=os.path.join(ROOT, "build"), help="directory with engine, sim and price")
    ap.add_argument("--web", default=os.path.join(ROOT, "web", "dist"), help="built website")
    ap.add_argument("--instance", default=None, help="name of this instance (letters, digits, - _); default: the port. Names the shared-memory object so several backends can run on one host (env RISK_INSTANCE)")
    ap.add_argument("--feed-port", type=int, default=None, help="UDP port of the simulated feed; default: 30001 plus the web port minus 8080, so instances do not share a feed")
    ap.add_argument("--no-sim", action="store_true", help="do not start the simulator (feed comes from elsewhere)")
    args = ap.parse_args(argv)
    port = args.port if args.port is not None else int(os.environ.get("PORT") or os.environ.get("RISK_PORT") or 8080)
    if not 1 <= port <= 65535:
        ap.error("port must be 1 to 65535")
    args.port = port
    args.instance = args.instance or os.environ.get("RISK_INSTANCE") or str(port)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.instance):
        ap.error("instance must be 1 to 64 letters, digits, '-' or '_'")
    if args.feed_port is None:
        args.feed_port = 30001 + (port - 8080) % 30000
    if not 1 <= args.feed_port <= 65534:
        ap.error("feed port must be 1 to 65534")
    settings = security.Settings.from_env(os.environ.get("RISK_HOST", args.host), port)
    problems = settings.problems()
    if problems:
        for p in problems:
            print(f"refusing to start: {p}", file=sys.stderr)
        return 2
    app = App(args, settings)
    Handler.app = app
    try:
        httpd = BoundedServer((settings.host, port), Handler, settings.max_connections)
    except OSError as e:
        print(f"cannot listen on {settings.host}:{port}: {e}", file=sys.stderr)
        app.close()
        return 1
    app.telemetry.start()
    app.manager.start()
    stop = threading.Event()
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: stop.set())
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print(json.dumps({"level": "info", "msg": "started", "listen": f"{settings.host}:{port}", "auth_required": settings.auth_required,
                      "binaries_ok": app.manager.binaries_ok}), flush=True)
    stop.wait()
    print(json.dumps({"level": "info", "msg": "shutting down"}), flush=True)
    httpd.shutdown()
    app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
