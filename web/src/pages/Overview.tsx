import { Link } from "react-router-dom";
import { useLive } from "../api/live";
import { ControlBar } from "../components/ControlBar";
import { LineChart } from "../components/charts/LineChart";
import { Badge, LiveGate, PageHead, Section, Stat } from "../components/ui";
import { clock, int, micros, millis, num, pct, signed, tone } from "../lib/format";
import { seriesOf } from "../lib/series";

export default function Overview() {
  const { history, status } = useLive();
  const external = status?.source.kind === "external";
  const { xs, data } = seriesOf(history, ["price", "spot"], 300);
  return (
    <>
      <PageHead title="Overview">Portfolio value and risk for the Bermudan put book, repriced continuously by the C++ engine.</PageHead>
      <LiveGate>
        {(e, s) => {
          const r = e.risk, p = s.portfolio, t = s.derived?.throughput, lat = s.derived?.latency.fast;
          const warnings: [string, string][] = [];
          if (r && !r.reliable) warnings.push(["Risk is unreliable", `${r.reason_text}. Spot is ${pct(r.move_pct, 3)} from the last repricing (limit \u00b1${num(e.config.max_move * 100, 2)}%); the last repricing is ${millis(r.base_age_ms)} old (limit ${millis(e.config.max_age_ms)}).`]);
          if (e.feeds.both_silent) warnings.push(["Both market-data feeds are silent", "Risk will go unreliable as the last repricing ages."]);
          else for (const f of ["a", "b"] as const) if (e.feeds[f].down) warnings.push([`Feed ${f.toUpperCase()} is silent`, "The engine is running on the other feed."]);
          if (e.counters.reprice_errors) warnings.push(["Repricing has failed", e.last_error ?? `${e.counters.reprice_errors} failures so far`]);
          for (const t of e.threads) if (t.status === "stalled") warnings.push([`The ${t.name} thread is not responding`, `No heartbeat for ${millis(t.heartbeat_age_ms)}.`]);
          const sinceDone = Date.now() - e.pricing.last_done_wall_ms;
          return (
            <>
              <ControlBar />
              {warnings.map(([title, body]) => <div key={title} className="banner bad" role="alert" style={{ marginTop: 16, marginBottom: 0 }}><strong>{title}</strong><p>{body}</p></div>)}
              {s.connection.config_error && (
                <div className="banner warn"><strong>The last configuration change was not applied</strong><p>{s.connection.config_error.message}. The previous configuration is running.</p></div>
              )}
              <div className="lead">
                <div><div className="cap">Portfolio value</div><div className="big">{num(p?.value, 4)}</div></div>
                <div>
                  <div className="cap">Risk status</div>
                  {r ? <div className="status-line">{r.reliable ? <Badge kind="ok">Reliable</Badge> : <Badge kind="bad">Unreliable</Badge>}</div> : <div className="status-line"><Badge kind="idle">Waiting for the first repricing</Badge></div>}
                  <div className="muted" style={{ marginTop: 4, fontSize: 13 }}>{r ? (r.reliable ? "Delta and gamma are inside every stale-risk limit." : r.reason_text) : "The engine is pricing for the first time."}</div>
                </div>
              </div>
              <Section title="Versions and timing">
                <div className="stats">
                  <Stat label="Market-data version" value={int(r?.market_version)} sub="newest sequence number received" />
                  <Stat label="Pricing version" value={int(r?.pricing_version)} sub={`${int(r?.version_lag)} updates behind the market`} tone={r && r.version_lag > 2000 ? "neg" : ""} />
                  <Stat label="Last successful pricing" value={e.pricing.last_done_wall_ms ? clock(e.pricing.last_done_wall_ms) : "\u2013"} sub={e.pricing.last_done_wall_ms ? `${num(Math.max(0, sinceDone) / 1000, 1)} s ago, took ${millis(e.pricing.last_full_ms)}` : "none yet"} />
                  <Stat label="Risk age" value={millis(r?.base_age_ms)} sub={`stale after ${millis(e.config.max_age_ms)}`} tone={r && !r.reliable ? "neg" : ""} />
                  <Stat label="Manual repricings" value={int(e.pricing.manual_requests)} sub="requested from this page" />
                </div>
              </Section>
              <Section title="Right now" note="Updates about five times a second">
                <div className="stats">
                  <Stat label="Spot" value={num(e.market.spot, 3)} sub={`volatility ${pct(e.market.vol * 100, 1).replace("+", "")}, rate ${pct(e.market.rate * 100, 2).replace("+", "")}`} />
                  <Stat label="Delta" value={signed(p?.delta, 4)} tone={tone(p?.delta)} sub="per unit of spot" />
                  <Stat label="Gamma" value={signed(p?.gamma, 4)} sub="per unit of spot squared" />
                  <Stat label="Spot move since last repricing" value={pct(r?.move_pct, 3)} sub={`limit ±${num(e.config.max_move * 100, 2)}%`} />
                  <Stat label="Last full repricing" value={millis(e.pricing.last_full_ms)} sub={`${int(e.config.paths)} paths, ${e.config.threads} thread${e.config.threads > 1 ? "s" : ""}`} />
                </div>
              </Section>
              <Section title="Last five minutes">
                <div className="grid cols-2">
                  <div><div className="chart-title">Portfolio value</div><div className="chart-sub">Published risk, including the fast delta-gamma updates between repricings</div>
                    <LineChart xs={xs} series={[{ name: "Portfolio value", color: "var(--series-1)", data: data[0] }]} yFormat={(v) => num(v, 2)} ariaLabel="Portfolio value over the last five minutes" legend={false} /></div>
                  <div><div className="chart-title">Spot</div><div className="chart-sub">{external ? "Market data from an external feed, arriving over UDP multicast" : "Simulated market data arriving over UDP multicast"}</div>
                    <LineChart xs={xs} series={[{ name: "Spot", color: "var(--series-2)", data: data[1] }]} yFormat={(v) => num(v, 2)} ariaLabel="Spot over the last five minutes" legend={false} step /></div>
                </div>
              </Section>
              <Section title="Engine" note={<Link to="/performance">Latency detail</Link>}>
                <div className="stats">
                  <Stat label="Market updates handled" value={int(t?.ticks_per_s)} unit="per second" sub={t ? `over the last ${Math.round(t.window_s)} s` : "measuring"} />
                  <Stat label="Update to published risk, median" value={micros(lat?.p50_us)} sub="user-space receive to shared memory" />
                  <Stat label="Update to published risk, p99" value={micros(lat?.p99_us)} />
                  <Stat label="Dropped market updates" value={int(e.feeds.gaps + e.feeds.queue_drops)} sub={`${int(e.feeds.old_or_dup)} duplicate copies discarded`} />
                  <Stat label="Unreliable risk" value={e.counters.published ? `${num((100 * e.counters.unreliable) / e.counters.published, 2)}%` : "–"} sub="share of published updates" />
                </div>
              </Section>
              <Section title="Positions" note={<Link to="/risk">Risk analytics</Link>}>
                <table>
                  <thead><tr><th>Strike</th><th className="n">Quantity</th><th className="n">Price</th><th className="n">Value</th><th className="n">Delta</th><th className="n">Gamma</th></tr></thead>
                  <tbody>{(p?.positions ?? []).map((q, i) => (
                    <tr key={i}><td className="num">{num(q.strike, 2)}</td><td className="n">{num(q.quantity, 2)}</td><td className="n">{num(q.price, 4)}</td><td className="n">{num(q.value, 4)}</td><td className={`n ${tone(q.delta_total)}`}>{signed(q.delta_total, 4)}</td><td className="n">{signed(q.gamma_total, 4)}</td></tr>
                  ))}</tbody>
                </table>
                <p className="note-text" style={{ marginTop: 10 }}>Position prices are from the last full Monte Carlo repricing (base spot {num(e.pricing.base_spot, 3)}). The portfolio value above also includes the delta-gamma adjustment for spot moves since then.</p>
              </Section>
            </>
          );
        }}
      </LiveGate>
    </>
  );
}
