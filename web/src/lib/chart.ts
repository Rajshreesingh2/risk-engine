import { bisector } from "d3-array";

/** Index of the point whose x is closest to `x`, for hover read-outs. Points must be sorted by x. */
export function nearestIndex(xs: number[], x: number): number {
  if (!xs.length) return -1;
  const i = bisector((d: number) => d).center(xs, x);
  return Math.max(0, Math.min(xs.length - 1, i));
}

/** Pads a [lo, hi] range so a line never touches the frame; a flat series still gets a visible range. */
export function paddedExtent(values: number[], pad = 0.08, floor?: number): [number, number] {
  let lo = Infinity, hi = -Infinity;
  for (const v of values) if (Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
  if (!Number.isFinite(lo)) return [0, 1];
  if (lo === hi) { const d = Math.abs(lo) * 0.01 || 0.5; return [lo - d, hi + d]; }
  const d = (hi - lo) * pad;
  return [floor !== undefined ? Math.max(floor, lo - d) : lo - d, hi + d];
}

/** Splits a series with gaps (null) into continuous runs, so a missing stretch is drawn as a break. */
export function runs<T>(items: (T | null)[]): T[][] {
  const out: T[][] = [];
  let cur: T[] = [];
  for (const it of items) {
    if (it === null) { if (cur.length) out.push(cur); cur = []; } else cur.push(it);
  }
  if (cur.length) out.push(cur);
  return out;
}

/** Axis for a rate that hovers near a constant: start at zero so small jitter is not blown up into a dramatic swing. */
export function rateDomain(values: (number | null)[]): [number, number] {
  const m = Math.max(1, ...values.filter((v): v is number => v !== null));
  return [0, m * 1.15];
}
