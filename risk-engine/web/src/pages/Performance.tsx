import { useState } from "react";
import { useLive } from "../api/live";
import { Histogram } from "../components/charts/Histogram";
import { LineChart } from "../components/charts/LineChart";
import { LiveGate, PageHead, Section, Stat } from "../components/ui";
import { int, micros, millis, num } from "../lib/format";
import { seriesOf } from "../lib/series";
import { rateDomain } from "../lib/chart";

const STAGES = [
  ["kernel", "Network to process", "Kernel receive timestamp to the moment the receiver reads the packet"],
  ["rx", "Receiver handling", "Packet read to market state updated and queued"],
  ["fast", "Update to published risk", "Packet read to delta-gamma risk written to shared memory"],
  ["full", "Full repricing", "One Monte Carlo repricing of the whole book"],
  ["publish", "Repricing to published", "Repricing finished to the new base visible to the fast path"],
] as const;

export default function Performance() {
  const { history } = useLive();
  const [stage, setStage] = useState<(typeof STAGES)[number][0]>("fast");
  const { xs, data } = seriesOf(history, ["fast_p99_us", "ticks_per_s"], 300);
  return (
    <>
      <PageHead title="Performance">Latency and throughput measured inside the engine on this machine. These are not benchmark claims; see the note on what they include.</PageHead>
      <LiveGate>
        {(e, s) => {
          const lat = s.derived!.latency, t = s.derived!.throughput;
          const cur = lat[stage];
          const meta = STAGES.find((x) => x[0] === stage)!;
          return (
            <>
              <div className="stats">
                <Stat label="Market updates published" value={int(t?.ticks_per_s)} unit="per second" />
                <Stat label="Packets received (both feeds)" value={int(t?.packets_per_s)} unit="per second" />
                <Stat label="Full repricings" value={num(t?.repricings_per_s, 1)} unit="per second" sub={`last took ${millis(e.pricing.last_full_ms)}`} />
                <Stat label="Updates skipped by repricer" value={int(e.feeds.skipped)} sub="repricer always takes the newest" />
              </div>
              <Section title="Latency by stage" note={`Last ${Math.round(s.derived!.window_s)} s of samples`}>
                <table>
                  <thead><tr><th>Stage</th><th className="n">Samples</th><th className="n">p50</th><th className="n">p99</th><th className="n">p99.9</th><th className="n">Max since start</th></tr></thead>
                  <tbody>{STAGES.map(([k, label, what]) => (
                    <tr key={k} aria-selected={stage === k}><td><button className="linklike" onClick={() => setStage(k)} title={what} style={{ all: "unset", cursor: "pointer", fontWeight: stage === k ? 600 : 400, textDecoration: "underline", textDecorationColor: "var(--line-strong)", textUnderlineOffset: 3 }}>{label}</button></td>
                      <td className="n">{int(lat[k].count)}</td><td className="n">{micros(lat[k].p50_us)}</td><td className="n">{micros(lat[k].p99_us)}</td><td className="n">{micros(lat[k].p999_us)}</td><td className="n">{micros(lat[k].max_us_since_start)}</td></tr>))}</tbody>
                </table>
                <p className="note-text" style={{ marginTop: 10 }}>Percentiles come from the engine's histogram, which has 12.5% wide buckets, so each is accurate to about 6%. The maximum is exact but covers the whole run, not just the window.</p>
              </Section>
              <div className="grid cols-2-1">
                <Section title={`Distribution: ${meta[1].toLowerCase()}`} note={meta[2]}>
                  <Histogram buckets={cur.buckets} widths={cur.bucket_widths_us} p50={cur.p50_us} p99={cur.p99_us} p999={cur.p999_us} ariaLabel={`Latency distribution, ${meta[1]}`} />
                </Section>
                <Section title="Reading these numbers">
                  <p className="note-text">The engine runs on a general-purpose Linux host here with other processes competing for {e.host.cpus} CPUs. The tail (p99 and p99.9) is dominated by scheduling, not by the code path. Numbers from a pinned, isolated physical machine will be very different, and should be measured there.</p>
                </Section>
              </div>
              <Section title="Update to published risk, p99, over five minutes">
                <LineChart xs={xs} series={[{ name: "p99", color: "var(--series-1)", data: data[0] }]} yFormat={(v) => micros(v)} ariaLabel="p99 latency over time" legend={false} yFloor={0} />
              </Section>
              <Section title="Market updates published per second">
                <LineChart xs={xs} series={[{ name: "Updates per second", color: "var(--series-2)", data: data[1] }]} yFormat={(v) => int(v)} ariaLabel="Throughput over time" legend={false} yDomain={rateDomain(data[1])} height={160} />
              </Section>
            </>
          );
        }}
      </LiveGate>
    </>
  );
}
