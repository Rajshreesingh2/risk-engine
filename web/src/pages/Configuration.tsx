import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import { useLive } from "../api/live";
import { useSession } from "../api/session";
import type { EngineConfig, Limits, SimConfig } from "../api/types";
import { check, NumberField } from "../components/Field";
import { Badge, ErrorNote, Loading, PageHead, Section } from "../components/ui";
import { megabytes } from "../lib/format";
import { Logs } from "./SystemHealth";

type Form = Record<string, string>;
const ENGINE_KEYS: [keyof EngineConfig, string, string?][] = [
  ["paths", "Pricing paths", "Monte Carlo paths per repricing"], ["threads", "Pricing threads"], ["buckets", "Regression buckets"],
  ["memory_mb", "Memory budget (MiB)", "Refuses to start above this"], ["max_move_pct", "Stale-risk limit (% spot move)", "Beyond this, risk is unreliable"],
  ["max_age_ms", "Maximum age of a repricing (ms)"],
];
const SIM_KEYS: [keyof SimConfig, string, string?][] = [
  ["rate", "Updates per second"], ["vol", "Volatility"], ["rf", "Risk-free rate"], ["tick_move", "Move per update", "Typical fractional step"],
  ["drop", "Packet loss", "Per feed, 0 to 1"], ["dup", "Duplicates", "0 to 1"], ["reorder", "Reordering", "0 to 1"], ["burst", "Burst size", "Packets sent back to back"],
];

export default function Configuration() {
  const { status, phase } = useLive();
  const { isAdmin } = useSession();
  const [limits, setLimits] = useState<Limits | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [eng, setEng] = useState<Form | null>(null);
  const [book, setBook] = useState<{ strike: string; quantity: string }[]>([]);
  const [sim, setSim] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => { api.limits().then(setLimits).catch((e) => setLoadErr(e.message)); }, []);
  const cfg = status?.config;
  const load = () => {
    if (!cfg) return;
    setEng(Object.fromEntries(ENGINE_KEYS.map(([k]) => [k, String(cfg.engine[k])])));
    setBook(cfg.engine.book.map((p) => ({ strike: String(p.strike), quantity: String(p.quantity) })));
    setSim(Object.fromEntries(SIM_KEYS.map(([k]) => [k, String(cfg.sim[k])])));
  };
  useEffect(() => { if (cfg && !eng) load(); }, [cfg]); // eslint-disable-line

  if (phase === "loading" || (!cfg && phase !== "backend_down")) return <><PageHead title="Configuration" /><Loading>Connecting to the backend</Loading></>;
  if (!cfg) return <><PageHead title="Configuration" /><ErrorNote title="The backend is not reachable">Start it with <code>python3 -m backend</code>.</ErrorNote></>;
  if (loadErr) return <><PageHead title="Configuration" /><ErrorNote title="Could not load the allowed ranges">{loadErr}</ErrorNote></>;
  if (!limits || !eng || !sim) return <><PageHead title="Configuration" /><Loading /></>;

  const engBad = ENGINE_KEYS.filter(([k]) => check(eng[k], limits.engine[k]));
  const simBad = SIM_KEYS.filter(([k]) => check(sim[k], limits.sim[k]));
  const bookBad = book.length < 1 || book.length > 50 || book.some((p) => check(p.strike, { min: 0.01, max: 1e6, integer: false }) || check(p.quantity, { min: -1e6, max: 1e6, integer: false }) || Number(p.quantity) === 0);
  const valid = engBad.length === 0 && simBad.length === 0 && !bookBad;

  const apply = async () => {
    setBusy(true); setResult(null);
    const patch = {
      engine: { ...Object.fromEntries(ENGINE_KEYS.map(([k]) => [k, Number(eng[k])])), book: book.map((p) => ({ strike: Number(p.strike), quantity: Number(p.quantity) })) },
      sim: Object.fromEntries(SIM_KEYS.map(([k]) => [k, Number(sim[k])])),
    };
    try {
      const r = await api.putConfig(patch);
      setResult({ ok: true, text: r.engine_restarted ? "Applied. The engine was restarted with the new configuration and is reporting again." : "Applied. Only the simulator changed, so the engine kept running." });
    } catch (e) { setResult({ ok: false, text: e instanceof ApiError ? e.message : String(e) }); load(); }
    finally { setBusy(false); }
  };
  const control = async (a: "start" | "stop" | "restart") => {
    setBusy(true); setResult(null);
    try { await api.engine(a); setResult({ ok: true, text: a === "stop" ? "Engine stopped. The risk pages show no data until you start it." : `Engine ${a === "start" ? "started" : "restarted"}.` }); }
    catch (e) { setResult({ ok: false, text: e instanceof Error ? e.message : String(e) }); } finally { setBusy(false); }
  };
  const state = status.connection.state;
  const planMb = status.engine?.config.memory_estimate_mb;

  return (
    <>
      <PageHead title="Configuration">Change how the engine prices and what it treats as stale. Engine settings restart the engine; if it refuses the new settings, the previous ones are restored.</PageHead>
      <Section title="Engine process" actions={<Badge kind={state === "connected" ? "ok" : state === "starting" || state === "restarting" ? "warn" : "bad"}>{state.replace("_", " ")}</Badge>}>
        <p className="note-text">{status.connection.message}{status.engine ? ` Planned pricing memory: ${megabytes(planMb)} of a ${megabytes(status.engine.config.memory_budget_mb)} budget.` : ""}</p>
        <div className="actions">
          <button className="btn secondary" disabled={!isAdmin || busy || state === "connected" || state === "starting"} onClick={() => control("start")}>Start engine</button>
          <button className="btn secondary" disabled={!isAdmin || busy} onClick={() => control("restart")}>Restart engine</button>
          <button className="btn danger" disabled={!isAdmin || busy || state === "stopped"} onClick={() => control("stop")}>Stop engine</button>
        </div>
      </Section>
      {!isAdmin && <div className="banner warn" role="note"><strong>Read-only</strong><p>You are viewing as a read-only visitor. Settings can be read here but changed only by an administrator: use Access in the sidebar to sign in.</p></div>}
      {result && <div className={`banner ${result.ok ? "ok" : "bad"}`} role="status"><strong>{result.ok ? "Done" : "Not applied"}</strong><p>{result.text}</p></div>}
      <Section title="Pricing and risk thresholds">
        <div className="form-grid">{ENGINE_KEYS.map(([k, label, hint]) => <NumberField key={k} id={`e-${k}`} label={label} hint={hint} value={eng[k]} onChange={(v) => setEng({ ...eng, [k]: v })} limit={limits.engine[k]} />)}</div>
      </Section>
      <Section title="Book" note="Bermudan puts, one row per strike">
        <table>
          <thead><tr><th>Strike</th><th>Quantity (negative is short)</th><th /></tr></thead>
          <tbody>{book.map((p, i) => (
            <tr key={i}>
              <td><input aria-label={`Strike, position ${i + 1}`} type="number" step="any" value={p.strike} aria-invalid={!!check(p.strike, { min: 0.01, max: 1e6, integer: false })} onChange={(e) => setBook(book.map((q, j) => (j === i ? { ...q, strike: e.target.value } : q)))} style={{ width: 120, padding: "5px 8px" }} /></td>
              <td><input aria-label={`Quantity, position ${i + 1}`} type="number" step="any" value={p.quantity} aria-invalid={!!check(p.quantity, { min: -1e6, max: 1e6, integer: false }) || Number(p.quantity) === 0} onChange={(e) => setBook(book.map((q, j) => (j === i ? { ...q, quantity: e.target.value } : q)))} style={{ width: 120, padding: "5px 8px" }} /></td>
              <td className="n"><button className="btn secondary" disabled={book.length <= 1} onClick={() => setBook(book.filter((_, j) => j !== i))}>Remove</button></td>
            </tr>))}</tbody>
        </table>
        <div className="actions"><button className="btn secondary" disabled={book.length >= 50} onClick={() => setBook([...book, { strike: "40", quantity: "1" }])}>Add position</button>
          {bookBad && <span className="neg">Each position needs a strike above 0 and a non-zero quantity. At most 50 positions.</span>}</div>
      </Section>
      {status.source.kind === "external" ? (
        <Section title="Market data" note="This backend did not start the simulator">
          <p className="note-text">The engine is reading an external feed (for example scripts/live_feed.py), so there are no simulator settings to change here. Volatility and the interest rate come from the program sending the feed.</p>
        </Section>
      ) : (
      <Section title="Simulated market data" note="Applied to the running simulator without restarting the engine">
        <div className="form-grid">{SIM_KEYS.map(([k, label, hint]) => <NumberField key={k} id={`s-${k}`} label={label} hint={hint} value={sim[k]} onChange={(v) => setSim({ ...sim, [k]: v })} limit={limits.sim[k]} />)}</div>
      </Section>
      )}
      <div className="actions" style={{ marginTop: 28 }}>
        <button className="btn" disabled={!isAdmin || busy || !valid} onClick={apply}>{busy ? "Applying" : "Apply changes"}</button>
        <button className="btn secondary" disabled={busy} onClick={() => { load(); setResult(null); }}>Discard edits</button>
        {!valid && <span className="neg">Fix the highlighted fields first.</span>}
      </div>
      {isAdmin && <Logs />}
    </>
  );
}
