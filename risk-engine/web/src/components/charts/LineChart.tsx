import { useMemo, useState } from "react";
import { line as d3line, area as d3area } from "d3-shape";
import { scaleLinear, scaleTime } from "d3-scale";
import { extent } from "d3-array";
import { nearestIndex, paddedExtent } from "../../lib/chart";
import { clock } from "../../lib/format";
import { useWidth } from "./useWidth";

export interface Series { name: string; color: string; data: (number | null)[]; dash?: string; width?: number; area?: boolean; hidden?: boolean }
export interface Marker { x?: number; y?: number; label: string }
interface Props {
  xs: number[]; series: Series[]; height?: number; xKind?: "time" | "linear"; yFormat?: (v: number) => string; xFormat?: (v: number) => string;
  yDomain?: [number, number]; markers?: Marker[]; ariaLabel: string; legend?: boolean; yFloor?: number; step?: boolean;
}
const M = { top: 8, right: 12, bottom: 24, left: 52 };

export function LineChart({ xs, series, height = 220, xKind = "time", yFormat = (v) => String(v), xFormat, yDomain, markers = [], ariaLabel, legend = true, yFloor, step }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const innerW = width - M.left - M.right, innerH = height - M.top - M.bottom;
  const shown = series.filter((s) => !s.hidden);
  const fx = xFormat ?? (xKind === "time" ? clock : (v: number) => String(v));

  const { x, y, yTicks, xTicks } = useMemo(() => {
    const [x0, x1] = extent(xs) as [number, number];
    const xd: [number, number] = x0 === undefined ? [0, 1] : x0 === x1 ? [x0 - 1, x1 + 1] : [x0, x1];
    const x: any = xKind === "time" ? scaleTime().domain(xd).range([0, innerW]) : scaleLinear().domain(xd).range([0, innerW]);
    const vals = shown.flatMap((s) => s.data.filter((v): v is number => v !== null)).concat(markers.filter((m) => m.y !== undefined).map((m) => m.y!));
    const y = scaleLinear().domain(yDomain ?? paddedExtent(vals, 0.1, yFloor)).range([innerH, 0]).nice(4);
    return { x, y, yTicks: y.ticks(4), xTicks: x.ticks(Math.max(2, Math.floor(innerW / 110))) as (number | Date)[] };
  }, [xs, shown, innerW, innerH, yDomain, yFloor, xKind, markers]);

  const paths = shown.map((s) => {
    const gen = d3line<number>().defined((_, i) => s.data[i] !== null).x((_, i) => x(xs[i])).y((_, i) => y(s.data[i] as number));
    if (step) gen.curve(stepCurve);
    const d = gen(xs.map((_, i) => i)) ?? "";
    const area = s.area ? d3area<number>().defined((_, i) => s.data[i] !== null).x((_, i) => x(xs[i])).y0(innerH).y1((_, i) => y(s.data[i] as number))(xs.map((_, i) => i)) ?? "" : "";
    return { s, d, area };
  });

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - r.left - M.left;
    if (px < 0 || px > innerW || !xs.length) return setHover(null);
    setHover(nearestIndex(xs, x.invert(px) instanceof Date ? +x.invert(px) : x.invert(px)));
  };
  const empty = xs.length === 0 || shown.every((s) => s.data.every((v) => v === null));
  const tipLeft = hover !== null ? Math.min(Math.max(M.left + x(xs[hover]) + 12, 0), width - 170) : 0;

  return (
    <div className="chart" ref={ref}>
      {legend && shown.length > 0 && (
        <div className="legend">{shown.map((s) => <span key={s.name}><i style={{ background: s.color, height: s.dash ? 0 : 2, borderTop: s.dash ? `2px dashed ${s.color}` : undefined }} />{s.name}</span>)}</div>
      )}
      <svg width={width} height={height} role="img" aria-label={ariaLabel} onPointerMove={onMove} onPointerLeave={() => setHover(null)}>
        <g transform={`translate(${M.left},${M.top})`}>
          <g className="grid">{yTicks.map((t) => <line key={t} x1={0} x2={innerW} y1={y(t)} y2={y(t)} />)}</g>
          <g className="axis">
            {yTicks.map((t) => <text key={t} x={-8} y={y(t)} dy="0.32em" textAnchor="end">{yFormat(t)}</text>)}
            {xTicks.map((t, i) => <text key={i} x={x(t)} y={innerH + 17} textAnchor="middle">{fx(+t)}</text>)}
          </g>
          {paths.map(({ s, area }) => area && <path key={s.name + "a"} d={area} fill={s.color} opacity={0.07} />)}
          {markers.map((m) => m.y !== undefined ? (
            <g key={m.label}><line x1={0} x2={innerW} y1={y(m.y)} y2={y(m.y)} stroke="var(--muted)" strokeDasharray="4 3" /><text className="axis" x={innerW} y={y(m.y) - 4} textAnchor="end" fill="var(--muted)" fontSize={11.5}>{m.label}</text></g>
          ) : m.x !== undefined && m.x >= x.domain()[0] && m.x <= x.domain()[1] ? (
            <g key={m.label}><line x1={x(m.x)} x2={x(m.x)} y1={0} y2={innerH} stroke="var(--muted)" strokeDasharray="4 3" /><text x={x(m.x) + 4} y={10} fill="var(--muted)" fontSize={11.5}>{m.label}</text></g>
          ) : null)}
          {paths.map(({ s, d }) => <path key={s.name} d={d} fill="none" stroke={s.color} strokeWidth={s.width ?? 1.6} strokeDasharray={s.dash} strokeLinejoin="round" />)}
          {hover !== null && <g><line x1={x(xs[hover])} x2={x(xs[hover])} y1={0} y2={innerH} stroke="var(--line-strong)" />
            {shown.map((s) => s.data[hover] !== null && <circle key={s.name} cx={x(xs[hover])} cy={y(s.data[hover] as number)} r={3} fill={s.color} />)}</g>}
        </g>
        {empty && <text x={width / 2} y={height / 2} textAnchor="middle" fill="var(--muted)" fontSize={13}>No data in this window yet</text>}
      </svg>
      {hover !== null && !empty && (
        <div className="tip" style={{ left: tipLeft }}>
          <div className="muted">{fx(xs[hover])}</div>
          {shown.map((s) => s.data[hover] !== null && <div key={s.name}><span><i style={{ background: s.color }} />{s.name}</span><span className="num">{yFormat(s.data[hover] as number)}</span></div>)}
        </div>
      )}
    </div>
  );
}

// Price histories are step functions between updates; a straight line would invent values that were never quoted.
const stepCurve = (ctx: any) => ({
  _x: 0, _y: 0, _started: false,
  areaStart() {}, areaEnd() {}, lineStart() { this._started = false; }, lineEnd() {},
  point(x: number, y: number) {
    if (!this._started) { ctx.moveTo(x, y); this._started = true; } else { ctx.lineTo(x, this._y); ctx.lineTo(x, y); }
    this._x = x; this._y = y;
  },
});
