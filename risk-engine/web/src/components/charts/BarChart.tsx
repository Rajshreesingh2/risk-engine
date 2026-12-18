import { scaleLinear } from "d3-scale";
import { useWidth } from "./useWidth";

interface Item { label: string; value: number }
/** Horizontal diverging bars: green to the right of zero, red to the left. Used for signed exposures. */
export function BarChart({ items, format, ariaLabel, signColors = true }: { items: Item[]; format: (v: number) => string; ariaLabel: string; signColors?: boolean }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const rowH = 30, labelW = 96, valueW = 78;
  const h = Math.max(1, items.length) * rowH + 8;
  const max = Math.max(1e-12, ...items.map((i) => Math.abs(i.value)));
  const lo = Math.min(0, ...items.map((i) => i.value)), hi = Math.max(0, ...items.map((i) => i.value));
  const x = scaleLinear().domain([lo === 0 && hi === 0 ? -1 : lo, hi === 0 && lo === 0 ? 1 : hi]).range([labelW, Math.max(labelW + 40, width - valueW)]);
  void max;
  return (
    <div className="chart" ref={ref}>
      <svg width={width} height={h} role="img" aria-label={ariaLabel}>
        <line x1={x(0)} x2={x(0)} y1={0} y2={h} stroke="var(--line-strong)" />
        {items.map((it, i) => {
          const y = 4 + i * rowH, x0 = x(0), x1 = x(it.value);
          const color = !signColors ? "var(--series-1)" : it.value < 0 ? "var(--neg)" : "var(--pos)";
          return (
            <g key={it.label}>
              <text x={0} y={y + 15} fontSize={12.5} fill="var(--ink-2)">{it.label}</text>
              <rect x={Math.min(x0, x1)} y={y + 4} width={Math.max(1, Math.abs(x1 - x0))} height={16} fill={color} opacity={0.85} />
              <text x={width} y={y + 16} textAnchor="end" fontSize={12.5} fill="var(--ink)" style={{ fontVariantNumeric: "tabular-nums" }}>{format(it.value)}</text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
