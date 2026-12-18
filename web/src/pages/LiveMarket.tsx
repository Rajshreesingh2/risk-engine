import { useState } from "react";
import { api, ApiError } from "../api/client";
import { useLive } from "../api/live";
import { useSession } from "../api/session";
import { ControlBar } from "../components/ControlBar";
import type { SimStatus } from "../api/types";
import { LineChart } from "../components/charts/LineChart";
import { Badge, ErrorNote, LiveGate, PageHead, Section, Stat } from "../components/ui";
import { int, millis, num, pct } from "../lib/format";
import { seriesOf } from "../lib/series";

export default function LiveMarket() {
  const { history, status } = useLive();
  const external = status?.source.kind === "external";
  const [win, setWin] = useState(300);
  const { xs, data } = seriesOf(history, ["spot", "vol", "rate"], win);
  return (
    <>
      <PageHead title="Live market">{external ? "What the engine is receiving and pricing from. This backend did not start the simulator, so the feed is whatever program is sending to the engine. With scripts/live_feed.py the spot is a real traded price; the volatility is an estimate and the rate is a constant that program was given." : "What the engine is receiving and pricing from. The feed is simulated; nothing here comes from an exchange."}</PageHead>
      <LiveGate>
        {(e, s) => (
          <>
            <ControlBar />
            <div className="stats" style={{ marginTop: 20 }}>
              <Stat label="Spot" value={num(e.market.spot, 4)} sub={`sequence ${int(e.market.seq)}`} />
              <Stat label="Volatility" value={pct(e.market.vol * 100, 2).replace("+", "")} />
              <Stat label="Risk-free rate" value={pct(e.market.rate * 100, 2).replace("+", "")} />
              <Stat label="Age of newest update" value={millis(e.market.age_ms)} />
              <Stat label="Feeds" value={<span style={{ fontSize: 16 }}><FeedBadge name="A" down={e.feeds.a.down} age={e.feeds.a.age_ms} /><br /><FeedBadge name="B" down={e.feeds.b.down} age={e.feeds.b.age_ms} /></span>} />
            </div>
            <Section title="Spot" actions={
              <div className="seg" role="group" aria-label="Chart window">{[[60, "1 min"], [300, "5 min"], [600, "10 min"]].map(([v, l]) => <button key={v} aria-pressed={win === v} onClick={() => setWin(v as number)}>{l}</button>)}</div>}>
              <LineChart xs={xs} series={[{ name: "Spot", color: "var(--series-1)", data: data[0] }]} height={280} yFormat={(v) => num(v, 2)} ariaLabel="Spot price" legend={false} step />
            </Section>
            <div className="grid cols-2">
              <Section title="Volatility"><LineChart xs={xs} series={[{ name: "Volatility", color: "var(--series-2)", data: data[1].map((v) => (v === null ? null : v * 100)) }]} height={160} yFormat={(v) => `${num(v, 1)}%`} ariaLabel="Volatility" legend={false} step /></Section>
              <Section title="Risk-free rate"><LineChart xs={xs} series={[{ name: "Rate", color: "var(--series-3)", data: data[2].map((v) => (v === null ? null : v * 100)) }]} height={160} yFormat={(v) => `${num(v, 2)}%`} ariaLabel="Risk-free rate" legend={false} step /></Section>
            </div>
            <Section title="Market state" note="What the feed carries">
              <p className="note-text">Each update is one full snapshot: sequence number, spot, volatility and rate. There is no order book, so there is no bid or ask to show; the spot is a single price, simulated or taken from the external feed. Both feeds carry the same numbered updates and the engine uses whichever copy arrives first.</p>
              <table style={{ marginTop: 12 }}>
                <thead><tr><th>Counter</th><th className="n">Value</th><th>Meaning</th></tr></thead>
                <tbody>
                  <tr><td>Newest sequence</td><td className="n">{int(e.market.seq)}</td><td className="muted">Market-data version</td></tr>
                  <tr><td>Gaps</td><td className={`n ${e.feeds.gaps ? "neg" : ""}`}>{int(e.feeds.gaps)}</td><td className="muted">Updates missing from both feeds</td></tr>
                  <tr><td>Dropped in the engine</td><td className={`n ${e.feeds.queue_drops ? "neg" : ""}`}>{int(e.feeds.queue_drops)}</td><td className="muted">Receiver to risk thread queue was full</td></tr>
                  <tr><td>Skipped by the repricer</td><td className="n">{int(e.feeds.skipped)}</td><td className="muted">Superseded before a full repricing started; by design the repricer always takes the newest</td></tr>
                  <tr><td>Duplicate or late copies</td><td className="n">{int(e.feeds.old_or_dup)}</td><td className="muted">The second copy of each update</td></tr>
                </tbody>
              </table>
            </Section>
            <Section title="Simulator controls" note="These change what the simulator sends. The engine only sees the resulting feed.">
              {s.sim ? <SimControls sim={s.sim} /> : <ErrorNote title="The simulator is not running">{s.source.kind === "external" ? "This backend was started without a simulator, so there is nothing to control." : "The backend restarts it automatically; if this stays, check the logs on System health."}</ErrorNote>}
            </Section>
          </>
        )}
      </LiveGate>
    </>
  );
}

function FeedBadge({ name, down, age }: { name: string; down: boolean; age: number | null }) {
  return <Badge kind={down ? "bad" : age !== null && age < 500 ? "ok" : "warn"}>Feed {name} {down ? "silent" : age !== null && age < 500 ? "live" : "slow"}</Badge>;
}

function SimControls({ sim }: { sim: SimStatus }) {
  const { canSim } = useSession();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [vol, setVol] = useState<string>("");
  const [jump, setJump] = useState("-3");
  const [loss, setLoss] = useState<string>("");
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null);
    try { await fn(); } catch (e) { setErr(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(false); }
  };
  const volNum = Number(vol), jumpNum = Number(jump), lossNum = Number(loss);
  return (
    <>
      {err && <ErrorNote title="The simulator rejected that">{err}</ErrorNote>}
      {!canSim && <p className="note-text" style={{ marginBottom: 12 }}>These controls change the shared simulation, so they need the admin token on this deployment. Use Admin sign-in at the top of the page.</p>}
      <fieldset disabled={!canSim} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
      <div className="form-grid">
        <div className="field"><label htmlFor="vol">Volatility</label>
          <input id="vol" type="number" step="0.01" placeholder={String(sim.vol)} value={vol} onChange={(e) => setVol(e.target.value)} aria-invalid={vol !== "" && !(volNum >= 0.01 && volNum <= 2)} />
          <div className="hint">Now {sim.vol}. Allowed 0.01 to 2. Changing it makes risk unreliable until the next repricing.</div></div>
        <div className="field"><label htmlFor="loss">Packet loss per feed (0 to 1)</label>
          <input id="loss" type="number" step="0.01" placeholder={String(sim.drop)} value={loss} onChange={(e) => setLoss(e.target.value)} aria-invalid={loss !== "" && !(lossNum >= 0 && lossNum <= 1)} />
          <div className="hint">Now {sim.drop} on each feed independently.</div></div>
        <div className="field"><label htmlFor="jump">Price shock (%)</label>
          <input id="jump" type="number" step="0.5" value={jump} onChange={(e) => setJump(e.target.value)} aria-invalid={!(jumpNum >= -20 && jumpNum <= 20)} />
          <div className="hint">Allowed −20 to 20.</div></div>
      </div>
      <div className="actions">
        <button className="btn" disabled={busy || vol === "" || !(volNum >= 0.01 && volNum <= 2)} onClick={() => run(async () => { await api.putConfig({ sim: { vol: volNum } }); setVol(""); })}>Apply volatility</button>
        <button className="btn secondary" disabled={busy || loss === "" || !(lossNum >= 0 && lossNum <= 1)} onClick={() => run(async () => { await api.putConfig({ sim: { drop: lossNum } }); setLoss(""); })}>Apply packet loss</button>
        <button className="btn secondary" disabled={busy || !(jumpNum >= -20 && jumpNum <= 20)} onClick={() => run(() => api.sim({ cmd: "jump", pct: jumpNum }))}>Send price shock</button>
        <button className="btn secondary" disabled={busy} onClick={() => run(() => api.sim({ cmd: sim.paused ? "resume" : "pause" }))}>{sim.paused ? "Resume feed" : "Pause feed"}</button>
        <button className="btn secondary" disabled={busy} onClick={() => run(() => api.sim({ cmd: "feed", feed: "a", on: !sim.feed_a }))}>{sim.feed_a ? "Cut feed A" : "Restore feed A"}</button>
        <button className="btn secondary" disabled={busy} onClick={() => run(() => api.sim({ cmd: "feed", feed: "b", on: !sim.feed_b }))}>{sim.feed_b ? "Cut feed B" : "Restore feed B"}</button>
      </div>
      </fieldset>
      <p className="note-text" style={{ marginTop: 14 }}>Sending {int(sim.rate)} updates per second. {sim.paused ? "The feed is paused, so the engine will mark risk unreliable as it ages." : ""} Packet loss applies to both feeds independently, so the engine can recover a lost update from the other copy.</p>
    </>
  );
}
