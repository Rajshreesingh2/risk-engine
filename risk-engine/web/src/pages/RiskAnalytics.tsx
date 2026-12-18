import { useEffect, useRef, useState } from "react";
import { api, waitForJob } from "../api/client";
import { useLive } from "../api/live";
import type { ScenarioResult, SensResult } from "../api/types";
import { BarChart } from "../components/charts/BarChart";
import { LineChart } from "../components/charts/LineChart";
import { ErrorNote, Loading, LiveGate, PageHead, Section, Stat } from "../components/ui";
import { paddedExtent } from "../lib/chart";
import { num, pct, signed, tone } from "../lib/format";

export default function RiskAnalytics() {
  return (
    <>
      <PageHead title="Risk analytics">Delta, gamma and exposure by position, and how well the fast delta-gamma update tracks a full repricing.</PageHead>
      <LiveGate>
        {(e, s) => {
          const p = s.portfolio;
          const rows = p?.positions ?? [];
          return (
            <>
              <div className="stats">
                <Stat label="Portfolio delta" value={signed(p?.delta, 4)} tone={tone(p?.delta)} sub="change in value per unit of spot" />
                <Stat label="Portfolio gamma" value={signed(p?.gamma, 4)} sub="change in delta per unit of spot" />
                <Stat label="Delta notional" value={signed(p?.delta_notional, 2)} sub="delta times spot" />
                <Stat label="Portfolio value" value={num(p?.value, 4)} />
              </div>
              <Section title="Exposure by position" note="Signed by quantity. Calls the engine's own per-position Monte Carlo Greeks.">
                <div className="grid cols-2">
                  <div><div className="chart-title">Delta</div><BarChart items={rows.map((r) => ({ label: `Strike ${num(r.strike, 0)}`, value: r.delta_total }))} format={(v) => signed(v, 4)} ariaLabel="Delta by position" /></div>
                  <div><div className="chart-title">Gamma</div><BarChart signColors={false} items={rows.map((r) => ({ label: `Strike ${num(r.strike, 0)}`, value: r.gamma_total }))} format={(v) => signed(v, 4)} ariaLabel="Gamma by position" /></div>
                </div>
                <table style={{ marginTop: 20 }}>
                  <thead><tr><th>Strike</th><th className="n">Quantity</th><th className="n">Value</th><th className="n">Delta</th><th className="n">Gamma</th><th className="n">Monte Carlo std. error</th></tr></thead>
                  <tbody>{rows.map((r, i) => <tr key={i}><td className="num">{num(r.strike, 2)}</td><td className="n">{num(r.quantity, 2)}</td><td className="n">{num(r.value, 4)}</td><td className={`n ${tone(r.delta_total)}`}>{signed(r.delta_total, 4)}</td><td className="n">{signed(r.gamma_total, 4)}</td><td className="n">{num(r.stderr * Math.abs(r.quantity), 4)}</td></tr>)}</tbody>
                </table>
              </Section>
              <Scenarios />
              <Sensitivity strikes={rows.map((r) => r.strike)} spot={e.market.spot} vol={e.market.vol} rate={e.market.rate} maxMove={e.config.max_move * 100} />
            </>
          );
        }}
      </LiveGate>
    </>
  );
}

function Sensitivity({ strikes, spot, vol, rate, maxMove }: { strikes: number[]; spot: number; vol: number; rate: number; maxMove: number }) {
  const { status } = useLive();
  const [strike, setStrike] = useState<number | null>(null);
  const [res, setRes] = useState<SensResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const chosen = strike ?? strikes[0] ?? 40;
  const pinned = useRef({ spot, vol, rate });                       // use the market as it was when the run started
  const run = async (k: number) => {
    setBusy(true); setErr(null);
    pinned.current = { spot, vol, rate };
    try {
      const job = await api.submit<SensResult>("sensitivity", { spot, vol, rate, strike: k, points: 41, span: 0.25, tree_steps: 2000 });
      const done = await waitForJob<SensResult>(job.id);
      if (done.status === "done") setRes(done.result); else setErr(done.error?.message ?? "The sensitivity run failed.");
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  useEffect(() => { if (status?.engine && !res && !busy && !err) void run(chosen); /* first load only */ }, [status?.engine]); // eslint-disable-line
  return (
    <Section title="Sensitivity to spot" actions={
      <span className="note"><label htmlFor="sens-strike">Strike </label>
        <select id="sens-strike" value={chosen} onChange={(e) => { setStrike(Number(e.target.value)); void run(Number(e.target.value)); }}>
          {[...new Set(strikes)].map((k) => <option key={k} value={k}>{num(k, 2)}</option>)}</select></span>}>
      <p className="note-text" style={{ marginBottom: 14 }}>Computed from the binomial-tree reference by <code>build/price</code>, not from the Monte Carlo engine, so it is an independent check. It is a snapshot at spot {num(pinned.current.spot, 2)}, volatility {num(pinned.current.vol * 100, 1)}%.</p>
      {err && <ErrorNote title="Could not compute the sensitivity">{err}</ErrorNote>}
      {busy && !res && <Loading>Computing 41 tree prices</Loading>}
      {res && (
        <>
          <div className="grid cols-3">
            <div><div className="chart-title">Price</div><div className="chart-sub">Exact curve against the delta-gamma approximation from today's spot</div>
              <LineChart xKind="linear" xs={res.curve.spot} xFormat={(v) => num(v, 1)} yFormat={(v) => num(v, 2)} yDomain={paddedExtent(res.curve.price, 0.05, 0)} markers={[{ x: res.input.spot, label: "spot" }]} ariaLabel="Price against spot"
                series={[{ name: "Tree price", color: "var(--series-1)", data: res.curve.price }, { name: "Delta-gamma", color: "var(--series-2)", data: res.curve.approx, dash: "5 3" }]} /></div>
            <div><div className="chart-title">Delta</div><div className="chart-sub">Bump-free, from the tree nodes</div>
              <LineChart xKind="linear" xs={res.curve.spot} xFormat={(v) => num(v, 1)} yFormat={(v) => num(v, 2)} markers={[{ x: res.input.spot, label: "spot" }]} ariaLabel="Delta against spot" legend={false}
                series={[{ name: "Delta", color: "var(--series-1)", data: res.curve.delta }]} /></div>
            <div><div className="chart-title">Gamma</div><div className="chart-sub">Largest near the exercise boundary</div>
              <LineChart xKind="linear" xs={res.curve.spot} xFormat={(v) => num(v, 1)} yFormat={(v) => num(v, 3)} markers={[{ x: res.input.spot, label: "spot" }]} ariaLabel="Gamma against spot" legend={false}
                series={[{ name: "Gamma", color: "var(--series-2)", data: res.curve.gamma }]} /></div>
          </div>
          <h3 style={{ font: "600 15px var(--sans)", margin: "28px 0 4px" }}>How far the fast update can be trusted</h3>
          <p className="note-text" style={{ marginBottom: 8 }}>Between full repricings the engine updates price with delta and gamma. The table shows the error of that update against an exact reprice after a spot move. The engine marks risk unreliable beyond {num(maxMove, 2)}%.</p>
          <table>
            <thead><tr><th>Spot move</th><th className="n">New spot</th><th className="n">Exact price</th><th className="n">Delta-gamma price</th><th className="n">Error</th><th className="n">Relative error</th><th>Inside limit</th></tr></thead>
            <tbody>{res.moves.map((m) => (
              <tr key={m.pct}><td className="num">{pct(m.pct, 2)}</td><td className="n">{num(m.spot, 3)}</td><td className="n">{num(m.full, 5)}</td><td className="n">{num(m.approx, 5)}</td><td className="n">{num(m.abs_error, 5)}</td><td className="n">{num(m.rel_error * 100, 4)}%</td>
                <td>{Math.abs(m.pct) <= maxMove ? "Yes" : <span className="muted">No</span>}</td></tr>))}</tbody>
          </table>
        </>
      )}
    </Section>
  );
}

/** Colour a P&L cell: green for gains, red for losses, intensity scaled to the largest move in the grid. */
function heatStyle(v: number | null, max: number): React.CSSProperties {
  if (v === null || max === 0) return {};
  const a = Math.min(1, Math.abs(v) / max) * 0.55;
  return { background: v >= 0 ? `rgba(27,122,75,${a})` : `rgba(179,38,30,${a})` };
}

function Scenarios() {
  const [res, setRes] = useState<ScenarioResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true); setErr(null);
    try {
      const job = await api.submit<ScenarioResult>("scenario", { tree_steps: 800 });
      const done = await waitForJob<ScenarioResult>(job.id);
      if (done.status === "done") setRes(done.result); else setErr(done.error?.message ?? "The scenario run failed.");
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const flat = res ? res.grid.pnl.flat().filter((v): v is number => v !== null) : [];
  const max = flat.length ? Math.max(...flat.map(Math.abs)) : 0;
  return (
    <Section title="Scenario analysis and stress tests" actions={<button className="btn" onClick={() => void run()} disabled={busy}>{busy ? "Running" : res ? "Run again" : "Run scenarios"}</button>}>
      <p className="note-text" style={{ marginBottom: 14 }}>Revalues the live book on an independent binomial tree at shocked spot and volatility. Profit and loss is against the unshocked tree value, so it does not depend on Monte Carlo noise. Nothing here changes the running engine.</p>
      {err && <ErrorNote title="Could not run the scenarios">{err}</ErrorNote>}
      {busy && !res && <Loading>Revaluing the book on a grid of shocks</Loading>}
      {!res && !busy && !err && <div className="empty">No scenario run yet. Choose Run scenarios.</div>}
      {res && (
        <>
          <div className="chart-title">Profit and loss: spot move (across) by volatility change in points (down)</div>
          <div style={{ overflowX: "auto" }}>
            <table className="heat" aria-label="Profit and loss grid">
              <thead><tr><th />{res.grid.spot_pct.map((x) => <th key={x}>{signed(x, 0)}%</th>)}</tr></thead>
              <tbody>{res.grid.vol_pts.map((v, i) => (
                <tr key={v}><th>{signed(v, 0)} vol</th>
                  {res.grid.pnl[i].map((x, j) => <td key={j} className={v === 0 && res.grid.spot_pct[j] === 0 ? "base" : ""} style={heatStyle(x, max)}>{x === null ? "n/a" : signed(x, 2)}</td>)}</tr>))}</tbody>
            </table>
          </div>
          <p className="note-text" style={{ margin: "8px 0 20px" }}>Base book value {num(res.base.value, 4)} on a {res.tree_steps}-step tree. Computed in {num(res.ms, 0)} ms.</p>
          <div className="chart-title">Named stress scenarios</div>
          <table>
            <thead><tr><th>Scenario</th><th className="n">Spot</th><th className="n">Vol (pts)</th><th className="n">Rate (bp)</th><th className="n">Book P&amp;L</th>{res.base.positions.map((p, i) => <th key={i} className="n">Strike {num(p.strike, 0)}</th>)}</tr></thead>
            <tbody>{res.scenarios.map((s) => (
              <tr key={s.name}><td>{s.name}</td><td className="n">{signed(s.spot_pct, 0)}%</td><td className="n">{signed(s.vol_pts, 0)}</td><td className="n">{signed(s.rate_bp, 0)}</td>
                <td className={`n ${tone(s.pnl)}`}>{s.pnl === null ? "n/a" : signed(s.pnl, 3)}</td>
                {s.by_position.map((x, i) => <td key={i} className={`n ${tone(x)}`}>{x === null ? "n/a" : signed(x, 3)}</td>)}</tr>))}</tbody>
          </table>
        </>
      )}
    </Section>
  );
}
