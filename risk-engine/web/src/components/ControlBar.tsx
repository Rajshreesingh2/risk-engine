import { useState } from "react";
import { api, ApiError } from "../api/client";
import { useLive } from "../api/live";
import { useSession } from "../api/session";

/** Start/pause and reset the simulated feed, and ask the engine to reprice now. Says why a control is unavailable. */
export function ControlBar() {
  const { status } = useLive();
  const { canSim, session } = useSession();
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const sim = status?.sim ?? null;
  const connected = status?.connection.state === "connected";
  const run = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true); setMsg(null);
    try { await fn(); setMsg({ ok: true, text: label }); } catch (e) { setMsg({ ok: false, text: e instanceof ApiError ? e.message : String(e) }); }
    finally { setBusy(false); }
  };
  const why = !sim ? "The simulator is not running." : !canSim ? "Simulator controls need the admin token on this deployment." : undefined;
  return (
    <div className="controlbar" role="group" aria-label="Simulation and repricing controls">
      <button className="btn" disabled={busy || !connected} onClick={() => run("Repricing requested. The engine prices the newest market snapshot now.", api.reprice)}
        title="Price the newest market snapshot immediately, without waiting for the next update">Reprice now</button>
      <button className="btn secondary" disabled={busy || !sim || !canSim} title={why}
        onClick={() => run(sim?.paused ? "Feed started." : "Feed paused.", () => api.sim({ cmd: sim?.paused ? "resume" : "pause" }))}>{sim?.paused ? "Start feed" : "Pause feed"}</button>
      <button className="btn secondary" disabled={busy || !sim || !canSim} title={why ?? "Restore the simulator's start-up settings and spot level"}
        onClick={() => run("Simulation reset to its start-up settings.", () => api.sim({ cmd: "reset" }))}>Reset simulation</button>
      <span className="grow" />
      <span role="status" aria-live="polite" className={msg ? (msg.ok ? "muted" : "neg") : "muted"}>
        {msg ? msg.text : sim ? (sim.paused ? "The feed is paused." : `Feed running at ${Math.round(sim.rate).toLocaleString("en-US")} updates per second.`) : session ? "No simulator." : ""}
      </span>
    </div>
  );
}
