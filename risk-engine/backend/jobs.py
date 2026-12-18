"""Pricing jobs run the `price` binary as a separate process, so a bad job can never disturb the live engine."""
from __future__ import annotations

import collections
import json
import os
import subprocess
import threading
import time
import uuid


class Busy(Exception):
    pass


class Jobs:
    def __init__(self, build_dir: str, engine_running=lambda: False):
        self.exe = os.path.join(build_dir, "price")
        self.engine_running = engine_running
        self.lock = threading.Lock()
        self.jobs: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self.active: set[str] = set()                         # kinds currently running: one of each

    def submit(self, kind: str, params: dict, timeout: float = 300.0, extra: list[str] | None = None) -> dict:
        if kind not in ("run", "sensitivity", "scenario"):
            raise ValueError(kind)
        if not os.access(self.exe, os.X_OK):
            raise FileNotFoundError("build/price was not found; build the C++ programs first")
        with self.lock:
            if kind in self.active:
                raise Busy(f"a {kind} job is already running")
            self.active.add(kind)
            job = {"id": uuid.uuid4().hex[:12], "kind": kind, "params": params, "status": "running",
                   "started": time.time() * 1000, "extra": extra or [], "engine_running_during_job": self.engine_running(), "result": None,
                   "error": None}
            self.jobs[job["id"]] = job
            while len(self.jobs) > 30:
                self.jobs.popitem(last=False)
        threading.Thread(target=self._run, args=(job, timeout), daemon=True).start()
        return job

    def _run(self, job: dict, timeout: float) -> None:
        argv = [self.exe, job["kind"]] + [f"{k}={v!r}" if isinstance(v, float) else f"{k}={v}" for k, v in job["params"].items()] + job["extra"]
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            try:
                out = json.loads(p.stdout)
            except ValueError:
                out = {"ok": False, "kind": "internal", "error": (p.stderr or p.stdout or "no output").strip()[:300]}
            if out.get("ok"):
                job["result"], job["status"] = out, "done"
            else:
                job["error"], job["status"] = {"kind": out.get("kind", "internal"), "message": out.get("error")}, "error"
        except subprocess.TimeoutExpired:
            job["error"], job["status"] = {"kind": "timeout", "message": f"the job took longer than {timeout:.0f} s and was stopped"}, "error"
        except OSError as e:
            job["error"], job["status"] = {"kind": "internal", "message": str(e)}, "error"
        finally:
            job["finished"] = time.time() * 1000
            with self.lock:
                self.active.discard(job["kind"])

    def get(self, job_id: str) -> dict | None:
        with self.lock:
            return self.jobs.get(job_id)

    def recent(self) -> list[dict]:
        with self.lock:
            return [{k: v for k, v in j.items() if k != "result"} for j in reversed(self.jobs.values())]
