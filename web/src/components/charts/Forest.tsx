import { scaleLinear } from "d3-scale";
import { num, signed } from "../../lib/format";
import { useWidth } from "./useWidth";

interface Row { label: string; value: number; ci: number }
/** Each Monte Carlo estimate with its 95% interval, against the binomial-tree reference line. */
export function Forest({ rows, reference, ariaLabel }: { rows: Row[]; reference: number; ariaLabel: string }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const M = { top: 14, right: 16, bottom: 28, left: 170 }, rowH = 40;
  const h = M.top + M.bottom + rows.length * rowH;
  const reach = Math.max(1e-6, ...rows.map((r) => Math.abs(r.value - reference) + r.ci)) * 1.25;
  const x = scaleLinear().domain([reference - reach, reference + reach]).range([0, width - M.left - M.right]);
  return (
    <div className="chart" ref={ref}>
      <svg width={width} height={h} role="img" aria-label={ariaLabel}>
        <g transform={`translate(${M.left},${M.top})`}>
          <g className="axis">{x.ticks(5).map((t) => <g key={t}><line className="tick" x1={x(t)} x2={x(t)} y1={0} y2={rows.length * rowH} stroke="var(--line)" /><text x={x(t)} y={rows.length * rowH + 18} textAnchor="middle">{num(t, 3)}</text></g>)}</g>
          <line x1={x(reference)} x2={x(reference)} y1={-6} y2={rows.length * rowH} stroke="var(--ink)" strokeWidth={1.5} />
          <text x={x(reference)} y={-8} textAnchor="middle" fontSize={11.5} fill="var(--ink)">tree {num(reference, 4)}</text>
          {rows.map((r, i) => {
            const cy = i * rowH + rowH / 2;
            return (
              <g key={r.label}>
                <text x={-12} y={cy} dy="0.32em" textAnchor="end" fontSize={12.5} fill="var(--ink-2)">{r.label}</text>
                <line x1={x(r.value - r.ci)} x2={x(r.value + r.ci)} y1={cy} y2={cy} stroke="var(--series-2)" strokeWidth={2} />
                <line x1={x(r.value - r.ci)} x2={x(r.value - r.ci)} y1={cy - 5} y2={cy + 5} stroke="var(--series-2)" />
                <line x1={x(r.value + r.ci)} x2={x(r.value + r.ci)} y1={cy - 5} y2={cy + 5} stroke="var(--series-2)" />
                <circle cx={x(r.value)} cy={cy} r={4.5} fill="var(--series-1)" />
                <title>{`${r.label}: ${num(r.value, 4)} (${signed(r.value - reference, 4)} vs tree), 95% interval ±${num(r.ci, 4)}`}</title>
              </g>
            );
          })}
        </g>
      </svg>
    </div>
  );
}
