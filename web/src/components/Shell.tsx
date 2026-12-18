import { NavLink, Outlet } from "react-router-dom";
import { useState } from "react";
import { useLive } from "../api/live";
import { useSession } from "../api/session";
import { duration } from "../lib/format";

export const PAGES = [
  { to: "/", label: "Overview" }, { to: "/market", label: "Live market" }, { to: "/risk", label: "Risk analytics" },
  { to: "/pricing", label: "Pricing engine" }, { to: "/performance", label: "Performance" }, { to: "/feed", label: "Market feed" },
  { to: "/system", label: "System health" }, { to: "/configuration", label: "Configuration" },
];

function Connection() {
  const { status, phase } = useLive();
  if (phase === "loading") return <span className="conn"><span className="dot" />Connecting</span>;
  if (phase === "backend_down" || !status) return <span className="conn"><span className="dot bad" />Backend unreachable</span>;
  const c = status.connection;
  const kind = c.state === "connected" ? "ok" : c.state === "starting" || c.state === "restarting" ? "warn" : "bad";
  const text = { connected: "Engine connected", starting: "Engine starting", no_telemetry: "Engine not reporting", stopped: "Engine stopped", failed: "Engine failed", restarting: "Engine restarting" }[c.state];
  return <span className="conn" title={c.message}><span className={`dot ${kind}`} />{text}{c.engine_pid && c.state === "connected" ? <span className="muted">pid {c.engine_pid}</span> : null}</span>;
}

function Access() {
  const { session, isAdmin, login, logout } = useSession();
  const [open, setOpen] = useState(false);
  const [token, setTokenText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  if (!session) return null;
  if (!session.auth_required) return <span className="tag" title="No admin token is configured, so every visitor can control this local instance">Local: full control</span>;
  if (isAdmin) return <span className="conn"><span className="tag">Admin</span><button className="linkbtn" onClick={logout}>Sign out</button></span>;
  return (
    <span className="conn">
      <span className="tag" title="Viewers can watch, run bounded pricing jobs and request a repricing">Viewer</span>
      {!open ? <button className="linkbtn" onClick={() => setOpen(true)}>Admin sign-in</button> : (
        <form className="signin" onSubmit={async (e) => { e.preventDefault(); const r = await login(token); setErr(r); if (!r) { setOpen(false); setTokenText(""); } }}>
          <label className="sr" htmlFor="admin-token">Admin token</label>
          <input id="admin-token" type="password" autoComplete="off" autoFocus value={token} onChange={(e) => setTokenText(e.target.value)} placeholder="Admin token" />
          <button className="btn" type="submit" disabled={token.length < 8}>Sign in</button>
          <button className="btn secondary" type="button" onClick={() => { setOpen(false); setErr(null); }}>Cancel</button>
          {err && <span className="neg" role="alert">{err}</span>}
        </form>
      )}
    </span>
  );
}

export function Shell() {
  const { status, phase } = useLive();
  const src = status?.source;
  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand"><strong>Bermudan risk engine</strong><span>Longstaff–Schwartz Monte Carlo with live delta and gamma</span></div>
        <nav className="nav" aria-label="Sections">
          {PAGES.map((p) => <NavLink key={p.to} to={p.to} end={p.to === "/"}>{p.label}</NavLink>)}
        </nav>
        <div className="side-foot">
          <span>{status?.engine ? `Engine up ${duration(status.engine.uptime_s)}` : "Engine offline"}</span>
          <span>{status?.engine ? `${status.engine.host.cpus} CPUs on this host` : ""}</span>
        </div>
      </aside>
      <div className="main">
        <div className="topbar">
          <Connection />
          <span style={{ marginLeft: "auto" }} />
          {src && <span className={`tag ${src.kind === "simulated" ? "sim" : ""}`} title={src.label}>{src.kind === "simulated" ? "Simulated market data" : "External market data"}</span>}
          {phase === "backend_down" && <span className="tag">Showing the last update received</span>}
          <Access />
        </div>
        <main className="page"><Outlet /></main>
      </div>
    </div>
  );
}
