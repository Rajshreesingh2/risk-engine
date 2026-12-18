import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useLive } from "../api/live";
import { useSession } from "../api/session";
import type { LogLine } from "../api/types";
import { LineChart } from "../components/charts/LineChart";
import { Badge, LiveGate, PageHead, Section, Stat } from "../components/ui";
import { clock, duration, int, megabytes, millis, num } from "../lib/format";
import { seriesOf } from "../lib/series";

export default function SystemHealth() {
  const { history } = useLive();
  const { isAdmin } = useSession();
  const { xs, data } = seriesOf(history, ["cpu_pct", "rss_mb"], 300);
  return (
    <>
      <PageHead title="System health">Resource use of the engine process, its worker threads, and the host it runs on.</PageHead>
      <LiveGate>
        {(e, s) => {
          const usedPct = 100 * (1 - e.host.mem_available_mb / e.host.mem_total_mb);
          return (
            <>
              <div className="stats">
                <Stat label="Engine CPU" value={num(e.process.cpu_pct, 0)} unit="%" sub={`100% is one core; host has ${e.host.cpus}`} />
                <Stat label="Engine memory" value={megabytes(e.process.rss_mb)} sub={`peak ${megabytes(e.process.peak_rss_mb)}`} />
                <Stat label="Planned pricing memory" value={megabytes(e.config.memory_estimate_mb)} sub={`budget ${megabytes(e.config.memory_budget_mb)}`} />
                <Stat label="Host memory in use" value={num(usedPct, 0)} unit="%" sub={`${megabytes(e.host.mem_available_mb)} free of ${megabytes(e.host.mem_total_mb)}`} />
                <Stat label="Host load (1 min)" value={num(e.host.load1, 2)} sub={`${e.host.cpus} CPUs`} />
              </div>
              <Section title="Queue and pricing freshness">
                <div className="stats">
                  <Stat label="Tick queue depth" value={int(e.queue.depth)} sub={`capacity ${int(e.queue.capacity)}`} />
                  <Stat label="Queue high-water mark" value={int(e.queue.high_water)} sub={`${num(100 * e.queue.high_water / Math.max(1, e.queue.capacity), 0)}% of capacity`} tone={e.queue.high_water > 0.8 * e.queue.capacity ? "neg" : ""} />
                  <Stat label="Dropped (queue full)" value={int(e.feeds.queue_drops)} tone={e.feeds.queue_drops > 0 ? "neg" : ""} sub={`${int(e.feeds.skipped)} ticks skipped by design`} />
                  <Stat label="Last successful repricing" value={e.pricing.last_done_wall_ms ? `${duration((Date.now() - e.pricing.last_done_wall_ms) / 1000)} ago` : "none yet"} sub={e.pricing.last_done_wall_ms ? new Date(e.pricing.last_done_wall_ms).toLocaleTimeString() : "waiting for the first repricing"} />
                  <Stat label="Risk state" value={e.risk?.reason_text ?? "–"} tone={e.risk && e.risk.reason !== 0 ? "neg" : ""} sub={`pricing v${int(e.risk?.pricing_version ?? 0)}, market v${int(e.risk?.market_version ?? 0)}`} />
                </div>
              </Section>
              <Section title="Workers">
                <table>
                  <thead><tr><th>Thread</th><th>Status</th><th className="n">CPU</th><th className="n">Last heartbeat</th><th className="n">Thread id</th></tr></thead>
                  <tbody>{e.threads.map((t) => (
                    <tr key={t.name}><td>{t.name}</td><td><Badge kind={t.status === "stalled" ? "bad" : t.status === "repricing" ? "warn" : "ok"}>{t.status === "repricing" ? `Repricing for ${millis(e.pricing.running_ms)}` : t.status === "stalled" ? "Stalled" : "Running"}</Badge></td>
                      <td className="n">{num(t.cpu_pct, 0)}%</td><td className="n">{millis(t.heartbeat_age_ms)}</td><td className="n">{t.tid || "–"}</td></tr>))}</tbody>
                </table>
                <p className="note-text" style={{ marginTop: 10 }}>The repricer shows “Repricing” while a Monte Carlo run is in progress; it does not update its heartbeat until the run ends. The pricing pool adds {Math.max(0, e.process.os_threads - 4)} short-lived worker threads when more than one thread is configured. Repricing failures so far: {int(e.counters.reprice_errors)}{e.last_error ? `, last: ${e.last_error}` : ""}.</p>
              </Section>
              <div className="grid cols-2">
                <Section title="Engine CPU, five minutes"><LineChart xs={xs} series={[{ name: "CPU", color: "var(--series-1)", data: data[0] }]} yFormat={(v) => `${num(v, 0)}%`} ariaLabel="Engine CPU" legend={false} yFloor={0} height={180} /></Section>
                <Section title="Engine memory, five minutes"><LineChart xs={xs} series={[{ name: "Resident memory", color: "var(--series-2)", data: data[1] }]} yFormat={(v) => `${num(v, 0)} MiB`} ariaLabel="Engine memory" legend={false} yFloor={0} height={180} /></Section>
              </div>
              <Section title="Processes">
                <dl className="kv">
                  <dt>Engine</dt><dd className="num">pid {s.connection.engine_pid}, up {duration(e.uptime_s)}, started {int(s.connection.starts)} time{s.connection.starts === 1 ? "" : "s"} by the backend</dd>
                  <dt>Simulator</dt><dd>{s.sim ? `Running, ${s.sim.paused ? "paused" : "sending"}` : s.source.kind === "external" ? "Not used" : "Not reporting"}</dd>
                  <dt>Crash restarts</dt><dd className="num">{s.connection.consecutive_crashes} consecutive</dd>
                </dl>
              </Section>
              {isAdmin ? <Logs /> : <Section title="Process log"><p className="note-text">The process log is available to administrators. Sign in from the sidebar.</p></Section>}
            </>
          );
        }}
      </LiveGate>
    </>
  );
}

export function Logs() {
  const [lines, setLines] = useState<LogLine[] | null>(null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    let alive = true;
    const load = () => api.logs(80).then((r) => { if (alive) { setLines(r.lines); setErr(false); } }).catch(() => alive && setErr(true));
    load();
    const id = setInterval(load, 3000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  return (
    <Section title="Process log" note="Engine and simulator output, newest last">
      {err && <p className="note-text">The backend did not answer the last log request.</p>}
      {lines && lines.length === 0 && <p className="note-text">Nothing logged yet.</p>}
      {lines && lines.length > 0 && <div className="logs" role="log" tabIndex={0}>{lines.map((l, i) => <div key={i} className={l.stream === "err" ? "e" : ""}>{clock(l.t)} {l.src}: {l.text}</div>)}</div>}
    </Section>
  );
}
