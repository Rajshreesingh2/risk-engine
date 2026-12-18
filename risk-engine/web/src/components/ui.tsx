import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { Engine, Status } from "../api/types";
import { useLive } from "../api/live";

export function PageHead({ title, children }: { title: string; children?: ReactNode }) {
  return <header className="page-head"><h1>{title}</h1>{children && <p>{children}</p>}</header>;
}
export function Section({ title, note, children, actions }: { title: string; note?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="section">
      <div className="section-head"><h2>{title}</h2>{actions ?? (note && <span className="note">{note}</span>)}</div>
      {children}
    </section>
  );
}
export function Stat({ label, value, unit, sub, tone }: { label: string; value: ReactNode; unit?: string; sub?: ReactNode; tone?: string }) {
  return (
    <div className="stat">
      <div className="label">{label}</div>
      <div className={`value ${tone ?? ""}`}>{value}{unit && <small>{unit}</small>}</div>
      {sub && <div className="sub">{sub}</div>}
    </div>
  );
}
export function Badge({ kind, children }: { kind: "ok" | "bad" | "warn" | "idle"; children: ReactNode }) {
  return <span className={`badge ${kind}`}>{children}</span>;
}
export function Loading({ children = "Loading" }: { children?: ReactNode }) {
  return <div className="loading" role="status"><span className="spinner" aria-hidden />{children}</div>;
}
export function ErrorNote({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="banner bad" role="alert"><strong>{title}</strong>{children && <p>{children}</p>}</div>;
}
export function Empty({ children }: { children: ReactNode }) { return <div className="empty">{children}</div>; }

/** Renders children only when the engine is reporting; otherwise says exactly why not. */
export function LiveGate({ children }: { children: (engine: Engine, status: Status) => ReactNode }) {
  const { status, phase } = useLive();
  if (phase === "loading") return <Loading>Connecting to the backend</Loading>;
  if (phase === "backend_down" && !status) return <ErrorNote title="The backend is not reachable">Start it with <code>python3 -m backend</code> and this page will reconnect on its own.</ErrorNote>;
  if (!status) return <Loading>Waiting for the first update</Loading>;
  if (!status.engine) {
    const c = status.connection;
    return (
      <div className="empty">
        <strong>No live data: {c.state.replace("_", " ")}.</strong>
        <p style={{ marginTop: 4 }}>{c.message} {c.state === "stopped" || c.state === "failed" ? <>Start it again from <Link to="/configuration">Configuration</Link>.</> : "This page fills in as soon as the engine reports."}</p>
      </div>
    );
  }
  return <>{children(status.engine, status)}</>;
}

export function Legend({ items }: { items: { name: string; color: string }[] }) {
  return <div className="legend">{items.map((i) => <span key={i.name}><i style={{ background: i.color }} />{i.name}</span>)}</div>;
}
