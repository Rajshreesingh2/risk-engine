"""Access control, rate limiting and deployment settings.

Two roles. A *viewer* (anyone who can reach the site) can watch everything the engine reports, run bounded pricing jobs and
ask for one repricing. An *admin* (holds RISK_ADMIN_TOKEN) can also change configuration, start and stop the engine and drive
the simulator. With no token set and a loopback-only bind (local development) everyone is an admin.

TLS is not terminated here: run behind a reverse proxy or a platform that provides HTTPS (see docs/DEPLOYMENT.md).
"""
from __future__ import annotations

import collections
import hmac
import ipaddress
import os
import threading
import time
from dataclasses import dataclass, field

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
MIN_TOKEN = 16

# What a viewer may ask a pricing job to do. Admins are limited only by the C++ programs' own ranges.
VIEWER_CAPS = {"train_paths": 200_000, "price_paths": 200_000, "tree_steps": 5000, "threads": 2, "memory_mb": 512,
               "dates": 120, "buckets": 30, "points": 61}


@dataclass
class Settings:
    host: str = "127.0.0.1"
    port: int = 8080
    admin_token: str | None = None
    allowed_hosts: set = field(default_factory=set)       # extra host names that may appear in the Host header
    trust_proxy: bool = False                              # take the client address from X-Forwarded-For
    public_sim: bool = False                               # let viewers drive the simulator too
    log_json: bool = True
    max_connections: int = 64

    @property
    def exposed(self) -> bool:
        return self.host not in LOOPBACK

    @property
    def auth_required(self) -> bool:
        return self.admin_token is not None

    def problems(self) -> list[str]:
        out = []
        if self.exposed and not self.admin_token:
            out.append("listening beyond localhost requires RISK_ADMIN_TOKEN (at least 16 characters)")
        if self.admin_token is not None and len(self.admin_token) < MIN_TOKEN:
            out.append(f"RISK_ADMIN_TOKEN must be at least {MIN_TOKEN} characters")
        if self.exposed and not self.allowed_hosts:
            out.append("listening beyond localhost requires RISK_ALLOWED_HOSTS (the public host name, comma separated)")
        try:
            if self.host not in LOOPBACK:
                ipaddress.ip_address(self.host)
        except ValueError:
            out.append(f"host must be an IP address, got '{self.host}'")
        return out

    def hosts(self) -> set:
        base = {f"localhost:{self.port}", f"127.0.0.1:{self.port}", f"[::1]:{self.port}"}
        for h in self.allowed_hosts:
            base |= {h, f"{h}:{self.port}"}
        return base

    def origins(self) -> set:
        out = {f"http://{h}" for h in self.hosts()} | {"http://localhost:5173", "http://127.0.0.1:5173"}
        out |= {f"https://{h}" for h in self.hosts()}
        return out

    @classmethod
    def from_env(cls, host: str, port: int, env=os.environ) -> "Settings":
        token = env.get("RISK_ADMIN_TOKEN") or None
        hosts = {h.strip().lower() for h in env.get("RISK_ALLOWED_HOSTS", "").split(",") if h.strip()}
        if not hosts and env.get("RENDER_EXTERNAL_HOSTNAME"):      # set by the Render platform itself, so a Render deploy needs no second step
            hosts = {env["RENDER_EXTERNAL_HOSTNAME"].strip().lower()}
        flag = lambda k: env.get(k, "").lower() in ("1", "true", "yes")
        return cls(host=env.get("RISK_HOST", host), port=int(env.get("PORT", env.get("RISK_PORT", port))), admin_token=token,
                   allowed_hosts=hosts, trust_proxy=flag("RISK_TRUST_PROXY"), public_sim=flag("RISK_PUBLIC_SIM"),
                   log_json=env.get("RISK_LOG", "json") != "off")


def token_ok(settings: Settings, presented: str | None) -> bool:
    if not settings.admin_token or not presented:
        return False
    return hmac.compare_digest(presented.encode(), settings.admin_token.encode())


class RateLimiter:
    """Sliding-window counter per key. Memory is bounded: idle keys are dropped and the table has a hard size cap."""

    def __init__(self, max_keys: int = 20000):
        self.hits: dict[str, collections.deque] = {}
        self.lock = threading.Lock()
        self.max_keys = max_keys

    def allow(self, key: str, limit: int, window: float, now: float | None = None) -> tuple[bool, float]:
        """Returns (allowed, seconds to wait if not)."""
        now = time.monotonic() if now is None else now
        with self.lock:
            q = self.hits.get(key)
            if q is None:
                if len(self.hits) >= self.max_keys:
                    self._sweep(now, window)
                    if len(self.hits) >= self.max_keys:
                        return False, window                  # table full of active keys: refuse rather than grow
                q = self.hits[key] = collections.deque()
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False, max(0.0, window - (now - q[0]))
            q.append(now)
            return True, 0.0

    def _sweep(self, now: float, window: float) -> None:
        for k in [k for k, q in self.hits.items() if not q or now - q[-1] > window]:
            del self.hits[k]


def client_ip(settings: Settings, peer: str, forwarded: str | None) -> str:
    if settings.trust_proxy and forwarded:
        last = forwarded.split(",")[-1].strip()               # the entry our own proxy appended
        try:
            return str(ipaddress.ip_address(last))
        except ValueError:
            pass
    return peer


def apply_caps(params: dict, caps: dict) -> str | None:
    for k, cap in caps.items():
        if k in params and params[k] > cap:
            return f"{k} is limited to {cap:,} on the public site; sign in as admin for larger runs"
    return None


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
                               "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
}
