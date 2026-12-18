"""Owns the two C++ child processes (engine and market simulator) and keeps them running.

Failure policy:
  * the engine exiting with code 1 within a few seconds of starting means it refused its configuration
    (for example the memory budget). That is not retried; the previous configuration is restored instead;
  * any other exit is a crash and is restarted with a growing delay, up to a limit;
  * the simulator is restarted the same way. Nothing here changes what the engine computes.
"""
from __future__ import annotations

import collections
import json
import os
import signal
import subprocess
import threading
import time

from . import validate
from .telemetry import Hub

REFUSAL_WINDOW_S = 5.0
MAX_CRASHES = 5


class Child:
    def __init__(self, name: str, logs: collections.deque, on_line=None):
        self.name, self.logs, self.on_line = name, logs, on_line
        self.proc: subprocess.Popen | None = None
        self.started = 0.0
        self.exit_code: int | None = None
        self.stdin_lock = threading.Lock()

    def start(self, argv: list[str]) -> None:
        self.exit_code = None
        self.started = time.time()
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, bufsize=1, start_new_session=True)
        for stream, label in ((self.proc.stdout, "out"), (self.proc.stderr, "err")):
            threading.Thread(target=self._pump, args=(stream, label, self.proc), daemon=True).start()

    def _pump(self, stream, label: str, proc) -> None:
        for line in stream:
            line = line.rstrip("\n")
            if self.on_line and self.on_line(line, label, proc):
                continue
            self.logs.append({"t": time.time() * 1000, "src": self.name, "stream": label, "text": line[:500]})

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def poll_exit(self) -> int | None:
        if self.proc is not None and self.proc.poll() is not None:
            self.exit_code = self.proc.returncode
        return self.exit_code

    def send(self, line: str) -> bool:
        with self.stdin_lock:
            try:
                self.proc.stdin.write(line + "\n")
                self.proc.stdin.flush()
                return True
            except (OSError, ValueError, AttributeError):
                return False

    def stop(self, timeout: float = 4.0) -> None:
        p = self.proc
        if p is None or p.poll() is not None:
            return
        try:
            p.send_signal(signal.SIGTERM)
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(2)
        except OSError:
            pass


class Manager:
    def __init__(self, build_dir: str, sock_path: str, hub: Hub, use_sim: bool = True, instance: str = "default", feed_port: int = 30001):
        self.build, self.sock_path, self.hub, self.use_sim = build_dir, sock_path, hub, use_sim
        # Everything that lives in a host-wide namespace is named per instance so two backends can share a machine.
        self.instance, self.feed_port, self.shm_name = instance, feed_port, "/risk_engine_" + instance
        self.cfg = validate.default_config()
        self.cfg_lock = threading.RLock()
        self.logs: collections.deque = collections.deque(maxlen=400)
        self.engine = Child("engine", self.logs)
        self.sim = Child("sim", self.logs, self._sim_line)
        self.want_engine = True
        self.crashes = 0
        self.restarts = 0
        self.next_engine_start = 0.0
        self.failed_message: str | None = None
        self.config_error: dict | None = None
        self.sim_status: dict | None = None
        self.sim_status_at = 0.0
        self.sim_crashes = 0
        self.next_sim_start = 0.0
        self._acks = collections.deque()
        self._ack_cv = threading.Condition()
        self._sim_cmd_lock = threading.Lock()
        self._stop = threading.Event()
        self.binaries_ok = all(os.access(os.path.join(build_dir, b), os.X_OK) for b in ("engine", "sim", "price"))

    # ---- command lines ---------------------------------------------
    def engine_argv(self) -> list[str]:
        e = self.cfg["engine"]
        return [os.path.join(self.build, "engine"), "--seconds", "604800", "--paths", str(e["paths"]),
                "--threads", str(e["threads"]), "--buckets", str(e["buckets"]), "--memory-mb", str(e["memory_mb"]),
                "--max-move", repr(e["max_move_pct"] / 100), "--max-age-ms", str(e["max_age_ms"]),
                "--book", validate.book_text(e["book"]), "--telemetry-socket", self.sock_path, "--telemetry-ms", "250",
                "--shm-name", self.shm_name, "--port", str(self.feed_port)]

    def sim_argv(self) -> list[str]:
        s = self.cfg["sim"]
        return [os.path.join(self.build, "sim"), "--continuous", "1", "--control-stdin", "1", "--rate", str(s["rate"]),
                "--vol", repr(s["vol"]), "--rf", repr(s["rf"]), "--tick-move", repr(s["tick_move"]),
                "--drop", repr(s["drop"]), "--dup", repr(s["dup"]), "--reorder", repr(s["reorder"]),
                "--burst", str(s["burst"]), "--port", str(self.feed_port)]

    def _sim_line(self, line: str, label: str, proc) -> bool:
        if label == "out" and line.startswith("{"):
            try:
                d = json.loads(line)
            except ValueError:
                return False
            if "sim" in d:
                self.sim_status, self.sim_status_at = d["sim"], time.time()
                return True
            if "ack" in d:
                with self._ack_cv:
                    self._acks.append(d)
                    self._ack_cv.notify_all()
                return True
        return False

    # ---- lifecycle ---------------------------------------------------
    def start(self) -> None:
        if not self.binaries_ok:
            self.failed_message = f"C++ binaries not found in {self.build}. Build them first (see README)."
            self.want_engine = False
        else:
            if self.use_sim:
                self._start_sim()
            self._start_engine()
        threading.Thread(target=self._supervise, daemon=True, name="supervisor").start()

    def _start_sim(self) -> None:
        self.sim.start(self.sim_argv())

    def _start_engine(self) -> None:
        self.hub.reset()
        self.failed_message = None
        self.engine.start(self.engine_argv())
        self.restarts += 1

    def shutdown(self) -> None:
        self._stop.set()
        self.want_engine = False
        self.engine.stop()
        self.sim.stop()

    def _last_errors(self, n: int = 3) -> str:
        lines = [l["text"] for l in self.logs if l["src"] == "engine" and l["stream"] == "err"][-n:]
        return " | ".join(lines) or "no message from the engine"

    def _supervise(self) -> None:
        while not self._stop.wait(0.5):
            now = time.time()
            if self.use_sim and self.binaries_ok and not self.sim.alive():
                if self.sim.poll_exit() is not None and now >= self.next_sim_start:
                    self.sim_crashes += 1
                    self.logs.append({"t": now * 1000, "src": "backend", "stream": "err",
                                      "text": f"simulator exited with code {self.sim.exit_code}; restarting"})
                    self.next_sim_start = now + min(10, 2 ** self.sim_crashes)
                    if self.sim_crashes <= MAX_CRASHES:
                        self._start_sim()
            elif self.sim.alive() and now - self.sim.started > 30:
                self.sim_crashes = 0
            if not self.want_engine:
                continue
            if self.engine.alive():
                if now - self.engine.started > 30:
                    self.crashes = 0
                continue
            code = self.engine.poll_exit()
            if code is None:
                continue
            if code == 1 and now - self.engine.started < REFUSAL_WINDOW_S:
                self.want_engine = False                      # refused its configuration; do not loop
                self.failed_message = f"engine refused to start: {self._last_errors()}"
                continue
            if self.crashes >= MAX_CRASHES:
                self.want_engine = False
                self.failed_message = f"engine crashed {self.crashes} times in a row (last exit code {code}); not restarting. {self._last_errors()}"
                continue
            if now >= self.next_engine_start:
                self.crashes += 1
                self.next_engine_start = now + min(10, 2 ** self.crashes)
                self.logs.append({"t": now * 1000, "src": "backend", "stream": "err",
                                  "text": f"engine exited with code {code}; restarting (attempt {self.crashes})"})
                self._start_engine()

    # ---- operator actions ------------------------------------------------
    def engine_action(self, action: str) -> dict:
        if not self.binaries_ok:
            return {"ok": False, "error": self.failed_message}
        with self.cfg_lock:
            if action == "stop":
                self.want_engine = False
                self.engine.stop()
                self.hub.reset()
            elif action in ("start", "restart"):
                self.engine.stop()
                self.want_engine, self.crashes, self.config_error = True, 0, None
                self._start_engine()
            else:
                return {"ok": False, "error": "unknown action"}
        return {"ok": True}

    def reprice_now(self) -> dict:
        """Asks the engine (SIGUSR1) to price the newest market snapshot immediately."""
        if not self.engine.alive():
            return {"ok": False, "error": "the engine is not running"}
        try:
            os.kill(self.engine.proc.pid, signal.SIGUSR1)
        except OSError as e:
            return {"ok": False, "error": f"could not signal the engine: {e}"}
        return {"ok": True}

    def wait_connected(self, timeout: float) -> tuple[bool, str]:
        end = time.time() + timeout
        while time.time() < end:
            age = self.hub.age()
            if self.engine.alive() and age is not None and age < 1.5:
                return True, ""
            if not self.engine.alive() and self.engine.poll_exit() is not None:
                return False, self._last_errors()
            time.sleep(0.1)
        return False, "engine did not report in time"

    def _restart_engine_with(self, engine_cfg: dict) -> tuple[bool, str]:
        self.cfg["engine"] = engine_cfg
        self.engine.stop()
        self.want_engine, self.crashes = True, 0
        self._start_engine()
        return self.wait_connected(8.0)

    def apply_config(self, patch: dict) -> dict:
        """Transactional: validate everything, apply engine then simulator, verify each, commit; undo every changed part on any failure."""
        with self.cfg_lock:
            new, restart, sim_changes = validate.merge_config(self.cfg, patch)       # 1. validate the whole proposal; nothing touched yet
            old_engine, old_sim = dict(self.cfg["engine"]), dict(self.cfg["sim"])    # 2. preserve the current configuration
            engine_changed = False

            def undo_engine(why: str) -> dict:
                ok, why2 = self._restart_engine_with(old_engine)
                self.config_error = {"t": time.time() * 1000, "message": why}
                return {"ok": False, "rolled_back": True, "restored_engine": ok,
                        "error": f"{why} The previous configuration was restored." + ("" if ok else f" The engine did not come back: {why2}")}

            if restart:                                                              # 3. apply: engine first (the step most likely to fail)
                if not self.binaries_ok:
                    return {"ok": False, "error": self.failed_message}
                ok, why = self._restart_engine_with(new["engine"])
                if not ok:                                                           # 4. verify
                    return undo_engine(f"engine did not accept the configuration: {why}.")
                engine_changed = True
            if sim_changes:                                                          # 3. apply: simulator
                ack = self.sim_command("set " + " ".join(f"{k}={v!r}" for k, v in sim_changes.items()))
                if not ack.get("ok"):                                                # 4. verify
                    # The simulator may have applied some of the keys before it refused: put every touched key back.
                    back = {k: old_sim[k] for k in sim_changes}
                    self.sim_command("set " + " ".join(f"{k}={v!r}" for k, v in back.items()))
                    msg = "simulator rejected the change: " + str(ack.get("error")) + "."
                    if engine_changed:
                        return undo_engine(msg)
                    return {"ok": False, "rolled_back": True, "error": msg + " Nothing was changed."}
                self.cfg["sim"].update(sim_changes)                                  # 5. commit
            if engine_changed:
                self.config_error = None
            return {"ok": True, "engine_restarted": engine_changed}

    def sim_command(self, line: str) -> dict:
        if not self.use_sim:
            return {"ok": False, "error": "this backend runs without the simulator (--no-sim)"}
        if not self.sim.alive():
            return {"ok": False, "error": "the simulator is not running"}
        with self._sim_cmd_lock:
            with self._ack_cv:
                self._acks.clear()
            if not self.sim.send(line):
                return {"ok": False, "error": "could not reach the simulator"}
            with self._ack_cv:
                if not self._ack_cv.wait_for(lambda: self._acks, timeout=2.0):
                    return {"ok": False, "error": "the simulator did not answer"}
                return self._acks.popleft()

    # ---- state -------------------------------------------------------------------
    def connection(self) -> dict:
        age = self.hub.age()
        alive = self.engine.alive()
        if self.failed_message and not alive:
            state, msg = "failed", self.failed_message
        elif not self.want_engine and not alive:
            state, msg = "stopped", "The engine is stopped."
        elif alive and age is not None and age < 2.0:
            state, msg = "connected", "Receiving telemetry from the C++ engine."
        elif alive and time.time() - self.engine.started < 8:
            state, msg = "starting", "The engine is starting."
        elif alive:
            state, msg = "no_telemetry", "The engine process is running but has stopped reporting."
        else:
            state, msg = "restarting", f"The engine exited (code {self.engine.exit_code}); restarting."
        return {"state": state, "message": msg, "engine_pid": self.engine.proc.pid if alive else None,
                "last_telemetry_age_s": age, "starts": self.restarts, "consecutive_crashes": self.crashes,
                "config_error": self.config_error}

    def source(self) -> dict:
        if not self.use_sim:
            return {"kind": "external", "label": "External multicast feed (no simulator started by this backend)"}
        sim_up = self.sim.alive() and time.time() - self.sim_status_at < 3
        return {"kind": "simulated", "running": sim_up,
                "label": "Simulated market data: build/sim over UDP multicast on loopback. Not a real exchange feed."}

    def status(self) -> dict:
        snap = self.hub.snapshot()
        conn = self.connection()
        fresh = snap is not None and snap["age_s"] < 2.0 and conn["state"] == "connected"
        out = {"ts": time.time() * 1000, "connection": conn, "source": self.source(),
               "sim": self.sim_status if self.use_sim and time.time() - self.sim_status_at < 3 else None,
               "config": self.cfg, "engine": snap["engine"] if fresh else None,
               "derived": snap["derived"] if fresh else None, "portfolio": None}
        if fresh:
            e = snap["engine"]
            risk, rows = e.get("risk"), e["pricing"]["positions"]
            out["portfolio"] = {
                "value": risk["price"] if risk else None, "delta": risk["delta"] if risk else None,
                "gamma": risk["gamma"] if risk else None,
                "delta_notional": risk["delta"] * e["market"]["spot"] if risk else None,
                "positions": [{**r, "value": r["quantity"] * r["price"], "delta_total": r["quantity"] * r["delta"],
                               "gamma_total": r["quantity"] * r["gamma"]} for r in rows],
            }
        return out
