import { useEffect, useRef, useState } from "react";
import { api, waitForJob } from "../api/client";
import { useLive } from "../api/live";
import type { Job, Limits, RunResult } from "../api/types";
import { Forest } from "../components/charts/Forest";
import { LineChart } from "../components/charts/LineChart";
import { check, NumberField } from "../components/Field";
import { Empty, ErrorNote, Loading, PageHead, Section } from "../components/ui";
import { int, megabytes, millis, num, signed } from "../lib/format";

const FIELDS: [string, string, string?][] = [
  ["spot", "Spot"], ["strike", "Strike"], ["vol", "Volatility", "Annual, as a fraction"], ["rate", "Risk-free rate", "As a fraction"],
  ["maturity", "Maturity (years)"], ["dates", "Exercise dates"], ["train_paths", "Training paths", "Fit the exercise rule"], ["price_paths", "Pricing paths", "Fresh paths for the price"],
  ["buckets", "Regression buckets"], ["threads", "Threads"], ["seed", "Random seed"], ["tree_steps", "Tree steps", "Reference price"],
];
const DEFAULTS: Record<string, string> = { spot: "36", strike: "40", vol: "0.2", rate: "0.06", maturity: "1", dates: "50", train_paths: "100000", price_paths: "100000", buckets: "10", threads: "2", seed: "42", tree_steps: "5000" };

export default function PricingEngine() {
  const { status } = useLive();
  const [limits, setLimits] = useState<Limits | null>(null);
  const [form, setForm] = useState<Record<string, string>>(DEFAULTS);
  const [job, setJob] = useState<Job<RunResult> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [past, setPast] = useState<Job<RunResult>[]>([]);
  const abort = useRef<AbortController | null>(null);
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    if (!running) return;
    const t0 = Date.now(); setElapsed(0);
    const id = setInterval(() => setElapsed((Date.now() - t0) / 1000), 250);
    return () => clearInterval(id);
  }, [running]);

  useEffect(() => { api.limits().then(setLimits).catch(() => setError("Could not load the allowed ranges from the backend.")); return () => abort.current?.abort(); }, []);

  const lim = limits?.price;
  const problems = FIELDS.filter(([k]) => check(form[k] ?? "", lim?.[k]) !== null);
  const set = (k: string) => (v: string) => setForm((f) => ({ ...f, [k]: v }));
  const useLiveMarket = () => { const m = status?.engine?.market; if (m) setForm((f) => ({ ...f, spot: String(Number(m.spot.toFixed(3))), vol: String(m.vol), rate: String(m.rate) })); };

  const run = async () => {
    setRunning(true); setError(null); setJob(null);
    abort.current = new AbortController();
    try {
      const params = Object.fromEntries(FIELDS.map(([k]) => [k, Number(form[k])]));
      const submitted = await api.submit<RunResult>("price", params);
      const done = await waitForJob<RunResult>(submitted.id, abort.current.signal);
      setJob(done);
      if (done.status === "done") setPast((p) => [done, ...p].slice(0, 5));
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setRunning(false); }
  };

  const res = job?.status === "done" ? job.result : null;
  return (
    <>
      <PageHead title="Pricing engine">Price a Bermudan put with Longstaff–Schwartz Monte Carlo and compare it with an independent binomial-tree price. Each run is a separate process, so it cannot disturb the live engine.</PageHead>
      <Section title="Run a pricing job" actions={<button className="btn secondary" onClick={useLiveMarket} disabled={!status?.engine}>Use live market</button>}>
        <div className="form-grid">
          {FIELDS.map(([k, label, hint]) => <NumberField key={k} id={`p-${k}`} label={label} hint={hint} value={form[k]} onChange={set(k)} limit={lim?.[k]} />)}
        </div>
        <div className="actions">
          <button className="btn" onClick={run} disabled={running || problems.length > 0 || !limits}>{running ? "Running" : "Run pricing"}</button>
          {running && <button className="btn secondary" onClick={() => abort.current?.abort()}>Stop waiting</button>}
          {problems.length > 0 && <span className="muted">Fix {problems.length} field{problems.length > 1 ? "s" : ""} to run.</span>}
        </div>
        {status?.engine && <p className="note-text" style={{ marginTop: 12 }}>The live engine is running on this machine ({status.engine.host.cpus} CPUs) and shares them with this job, so timings below include that contention.</p>}
      </Section>
      {running && <Loading>Pricing in a separate process, {elapsed.toFixed(1)} s elapsed. The run reports no partial progress; a 100,000-path run takes about a second, ten million take a minute or more.</Loading>}
      {error && <ErrorNote title="The pricing request failed">{error}</ErrorNote>}
      {job?.status === "error" && job.error && (
        <ErrorNote title={job.error.kind === "memory_budget" ? "Refused: over the memory budget" : job.error.kind === "invalid_input" ? "The engine rejected an input" : "The pricing job failed"}>
          {job.error.message}{job.error.kind === "memory_budget" ? ". Lower the path counts, dates or threads, or raise the budget in the engine's configuration." : ""}</ErrorNote>
      )}
      {!res && !running && !error && !job && <Empty>No result yet. Set the contract and path counts above and choose Run pricing.</Empty>}
      {res && <Result res={res} />}
      {past.length > 1 && (
        <Section title="Earlier runs this session">
          <table><thead><tr><th>Spot</th><th className="n">Paths (train / price)</th><th className="n">Tree</th><th className="n">Bucketed</th><th className="n">Error</th><th className="n">Total time</th></tr></thead>
            <tbody>{past.slice(1).map((j) => j.result && (
              <tr key={j.id}><td className="num">{num(j.result.input.spot, 2)}</td><td className="n">{int(j.result.config.train_paths)} / {int(j.result.config.price_paths)}</td><td className="n">{num(j.result.tree.price, 4)}</td><td className="n">{num(j.result.runs[0].price, 4)}</td><td className="n">{signed(j.result.runs[0].price_error, 4)}</td><td className="n">{millis(j.result.runs[0].total_ms)}</td></tr>))}</tbody></table>
        </Section>
      )}
    </>
  );
}

function Result({ res }: { res: RunResult }) {
  const bound = res.boundary;
  return (
    <>
      <Section title="Result" note={`Tree reference ${num(res.tree.price, 4)} from ${int(res.tree.steps)} steps in ${millis(res.tree.ms)}`}>
        <table>
          <thead><tr><th>Method</th><th className="n">Price</th><th className="n">95% interval</th><th className="n">Error vs tree</th><th className="n">Delta</th><th className="n">Gamma</th><th className="n">Train</th><th className="n">Price</th></tr></thead>
          <tbody>
            <tr><td><strong>Binomial tree</strong> <span className="muted">reference</span></td><td className="n">{num(res.tree.price, 4)}</td><td className="n">{"–"}</td><td className="n">{"–"}</td><td className="n">{signed(res.tree.delta, 4)}</td><td className="n">{signed(res.tree.gamma, 4)}</td><td className="n">{"–"}</td><td className="n">{millis(res.tree.ms)}</td></tr>
            {res.runs.map((r) => (
              <tr key={r.name}><td>{r.name} <span className="muted">{r.buckets} bucket{r.buckets > 1 ? "s" : ""}</span></td><td className="n">{num(r.price, 4)}</td><td className="n">{"±"}{num(r.ci95, 4)}</td><td className={`n ${Math.abs(r.price_error) > r.ci95 ? "neg" : ""}`}>{signed(r.price_error, 4)}</td>
                <td className="n">{signed(r.delta, 4)}</td><td className="n">{signed(r.gamma, 4)}</td><td className="n">{millis(r.train_ms)}</td><td className="n">{millis(r.price_ms)}</td></tr>))}
          </tbody>
        </table>
        <p className="note-text" style={{ marginTop: 10 }}>The interval measures pricing noise only. Error against the tree also includes the bias from fitting the exercise rule on a finite training set, so it can sit outside the interval (shown in red). Delta and gamma come from bump-and-reprice on common random numbers with a {num(res.config.bump * 100, 1)}% bump.</p>
      </Section>
      <div className="grid cols-2">
        <Section title="Pricing accuracy" note="Estimate with 95% interval">
          <Forest reference={res.tree.price} ariaLabel="Monte Carlo estimates against the tree reference" rows={res.runs.map((r) => ({ label: r.name, value: r.price, ci: r.ci95 }))} />
        </Section>
        <Section title="Exercise boundary" note="Spot below which exercising beats waiting">
          <LineChart xKind="linear" xs={bound.time} xFormat={(v) => `${num(v, 2)} y`} yFormat={(v) => num(v, 1)} height={220} ariaLabel="Exercise boundary over time"
            series={[{ name: "Tree", color: "var(--series-1)", data: bound.tree }, { name: "Monte Carlo (bucketed)", color: "var(--series-2)", data: bound.monte_carlo, dash: "5 3" }]} />
        </Section>
      </div>
      {res.convergence && res.convergence.length > 1 && (
        <Section title="Convergence" note="Price from the first 1/16, 1/8, 1/4, 1/2 and all of the pricing paths, using the first variant's exercise rule">
          <div className="grid cols-2">
            <LineChart xKind="linear" xs={res.convergence.map((c) => c.paths)} xFormat={(v) => int(v)} yFormat={(v) => num(v, 3)} height={200} ariaLabel="Price estimate against number of pricing paths"
              series={[{ name: "Monte Carlo", color: "var(--series-2)", data: res.convergence.map((c) => c.price) }, { name: "Tree", color: "var(--series-1)", data: res.convergence.map(() => res.tree.price), dash: "5 3" }]} />
            <table>
              <thead><tr><th className="n">Paths</th><th className="n">Price</th><th className="n">Std. error</th><th className="n">Error vs tree</th></tr></thead>
              <tbody>{res.convergence.map((c) => <tr key={c.paths}><td className="n">{int(c.paths)}</td><td className="n">{num(c.price, 4)}</td><td className="n">{num(c.stderr, 4)}</td><td className="n">{signed(c.error, 4)}</td></tr>)}</tbody>
            </table>
          </div>
          <p className="note-text" style={{ marginTop: 8 }}>The standard error falls roughly with the square root of the path count. The error against the tree stops shrinking once it is dominated by the exercise-rule bias, not noise.</p>
        </Section>
      )}
      <Section title="Cost" note={`${res.hardware_threads} hardware threads on this host`}>
        <dl className="kv">
          <dt>Path simulation</dt><dd className="num">{millis(res.simulate_ms)} for {int(res.config.train_paths)} training and {int(res.config.price_paths)} pricing paths</dd>
          <dt>Memory estimate</dt><dd className="num">{megabytes(res.memory.estimate_mb)} of a {megabytes(res.memory.budget_mb)} budget (training matrix {megabytes(res.memory.train_matrix_mb)}, pricing matrix {megabytes(res.memory.price_matrix_mb)})</dd>
          <dt>Random seed</dt><dd className="num">{res.config.seed}, with {res.config.threads} thread{res.config.threads > 1 ? "s" : ""}; results do not depend on the thread count</dd>
        </dl>
      </Section>
    </>
  );
}
