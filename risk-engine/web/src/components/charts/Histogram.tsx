import { scaleLinear, scaleLog } from "d3-scale";
import { micros } from "../../lib/format";
import { useWidth } from "./useWidth";

interface Props { buckets: [number, number][]; widths: number[]; p50: number | null; p99: number | null; p999: number | null; ariaLabel: string; height?: number }
/** Latency distribution: bar height is the share of samples in the engine's histogram bucket, x axis is logarithmic. */
export function Histogram({ buckets, widths, p50, p99, p999, ariaLabel, height = 230 }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const M = { top: 22, right: 12, bottom: 26, left: 48 };
  const iw = width - M.left - M.right, ih = height - M.top - M.bottom;
  const total = buckets.reduce((a, [, c]) => a + c, 0);
  if (!total) return <div className="chart" ref={ref}><div className="empty">No samples in the last window yet.</div></div>;
  const lo = Math.max(0.1, buckets[0][0] * 0.8), hi = (buckets[buckets.length - 1][0] + widths[widths.length - 1]) * 1.25;
  const x = scaleLog().domain([lo, hi]).range([0, iw]);
  const share = buckets.map(([, c]) => (100 * c) / total);
  const y = scaleLinear().domain([0, Math.max(...share) * 1.1]).range([ih, 0]).nice(4);
  const decades: number[] = [];
  for (let d = Math.floor(Math.log10(lo)); d <= Math.ceil(Math.log10(hi)); d++) for (const m of [1, 2, 5]) { const v = m * 10 ** d; if (v >= lo && v <= hi) decades.push(v); }
  const marks = [["p50", p50], ["p99", p99], ["p99.9", p999]] as const;
  return (
    <div className="chart" ref={ref}>
      <svg width={width} height={height} role="img" aria-label={ariaLabel}>
        <g transform={`translate(${M.left},${M.top})`}>
          <g className="grid">{y.ticks(4).map((t) => <line key={t} x1={0} x2={iw} y1={y(t)} y2={y(t)} />)}</g>
          <g className="axis">
            {y.ticks(4).map((t) => <text key={t} x={-8} y={y(t)} dy="0.32em" textAnchor="end">{t}%</text>)}
            {decades.map((t) => <text key={t} x={x(t)} y={ih + 17} textAnchor="middle">{micros(t)}</text>)}
          </g>
          {buckets.map(([l], i) => {
            const x0 = x(l), x1 = x(l + widths[i]);
            return <rect key={l} x={x0} y={y(share[i])} width={Math.max(1, x1 - x0 - 0.5)} height={ih - y(share[i])} fill="var(--series-2)" opacity={0.75} />;
          })}
          {marks.map(([name, v], k) => v !== null && v >= lo && v <= hi && (
            <g key={name}><line x1={x(v)} x2={x(v)} y1={-6} y2={ih} stroke="var(--ink)" strokeDasharray={k ? "4 3" : undefined} />
              <text x={x(v)} y={-9} fontSize={11.5} textAnchor="middle" fill="var(--ink)">{name}</text></g>
          ))}
        </g>
      </svg>
    </div>
  );
}
