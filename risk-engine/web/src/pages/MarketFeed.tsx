import { useLive } from "../api/live";
import type { FeedStats } from "../api/types";
import { LineChart } from "../components/charts/LineChart";
import { Badge, LiveGate, PageHead, Section, Stat } from "../components/ui";
import { int, millis, num } from "../lib/format";
import { seriesOf } from "../lib/series";
import { rateDomain } from "../lib/chart";

function feedKind(f: FeedStats): ["ok" | "bad" | "warn", string] {
  if (f.down) return ["bad", "Silent"];
  if (f.age_ms === null) return ["warn", "No packets yet"];
  return f.age_ms < 500 ? ["ok", "Live"] : ["warn", "Slow"];
}

export default function MarketFeed() {
  const { history } = useLive();
  const { xs, data } = seriesOf(history, ["ticks_per_s"], 300);
  return (
    <>
      <PageHead title="Market feed">Two redundant UDP multicast feeds carry the same numbered updates. The engine takes whichever copy arrives first and tracks the health of each feed separately.</PageHead>
      <LiveGate>
        {(e, s) => {
          const f = e.feeds;
          return (
            <>
              {f.both_silent && <div className="banner bad"><strong>Both feeds are silent</strong><p>Risk is marked unreliable until market data returns.</p></div>}
              <div className="stats">
                <Stat label="Newest sequence number" value={int(e.market.seq)} />
                <Stat label="Risk based on sequence" value={int(e.pricing.base_seq)} sub={`${int(e.risk?.version_lag)} updates behind`} />
                <Stat label="Gaps (updates never received)" value={int(f.gaps)} tone={f.gaps ? "neg" : ""} sub="after combining both feeds" />
                <Stat label="Duplicate or late copies" value={int(f.old_or_dup)} sub="expected: each update arrives twice" />
                <Stat label="Malformed packets" value={int(f.malformed)} tone={f.malformed ? "neg" : ""} />
                <Stat label="Internal queue drops" value={int(f.queue_drops)} tone={f.queue_drops ? "neg" : ""} sub="receiver to risk thread" />
              </div>
              <Section title="Feeds">
                <table>
                  <thead><tr><th>Feed</th><th>Status</th><th className="n">Packets</th><th className="n">Used first</th><th className="n">Gaps</th><th className="n">Duplicates or late</th><th className="n">Last sequence</th><th className="n">Since last packet</th></tr></thead>
                  <tbody>{(["a", "b"] as const).map((k) => {
                    const x = f[k], [kind, label] = feedKind(x);
                    return <tr key={k}><td>Feed {k.toUpperCase()} <span className="muted">{k === "a" ? e.config.group_a : e.config.group_b}:{e.config.port + (k === "a" ? 0 : 1)}</span></td><td><Badge kind={kind}>{label}</Badge></td>
                      <td className="n">{int(x.packets)}</td><td className="n">{int(x.won)}</td><td className="n">{int(x.gaps)}</td><td className="n">{int(x.old_or_dup)}</td><td className="n">{int(x.last_seq)}</td><td className="n">{millis(x.age_ms)}</td></tr>;
                  })}</tbody>
                </table>
                <p className="note-text" style={{ marginTop: 10 }}>A feed is called silent after 500 ms without a packet while the other is alive. “Used first” counts the updates where that feed's copy arrived first and was the one used.</p>
              </Section>
              <div className="grid cols-2">
                <Section title="Updates per second"><LineChart xs={xs} series={[{ name: "Updates per second", color: "var(--series-1)", data: data[0] }]} yFormat={(v) => int(v)} ariaLabel="Updates per second" legend={false} yDomain={rateDomain(data[0])} height={180} /></Section>
                <Section title="Fault injection in the simulator">
                  {s.sim ? (
                    <dl className="kv">
                      <dt>Packet loss</dt><dd className="num">{num(s.sim.drop * 100, 1)}% per feed</dd>
                      <dt>Duplicates</dt><dd className="num">{num(s.sim.dup * 100, 1)}%</dd>
                      <dt>Reordering</dt><dd className="num">{num(s.sim.reorder * 100, 1)}%</dd>
                      <dt>Feed A sender</dt><dd>{s.sim.feed_a ? "On" : "Cut"}</dd><dt>Feed B sender</dt><dd>{s.sim.feed_b ? "On" : "Cut"}</dd>
                      <dt>Sent by simulator</dt><dd className="num">A {int(s.sim.sent[0])}, B {int(s.sim.sent[1])}</dd>
                      <dt>Dropped by simulator</dt><dd className="num">A {int(s.sim.dropped[0])}, B {int(s.sim.dropped[1])}</dd>
                    </dl>
                  ) : <p className="note-text">The simulator is not reporting, so there is no injected fault to show.</p>}
                </Section>
              </div>
            </>
          );
        }}
      </LiveGate>
    </>
  );
}
