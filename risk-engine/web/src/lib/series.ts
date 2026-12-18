import type { Point } from "../api/types";

/** Turns the history (with null gaps) into aligned x and y arrays for a chart. A gap becomes a null y at the previous x. */
export function seriesOf(history: (Point | null)[], keys: (keyof Point)[], seconds: number): { xs: number[]; data: (number | null)[][] } {
  const last = [...history].reverse().find((p) => p !== null);
  const cutoff = (last?.t ?? Date.now()) - seconds * 1000;
  const xs: number[] = [];
  const data: (number | null)[][] = keys.map(() => []);
  let prevX = cutoff;
  for (const p of history) {
    if (p === null) { if (!xs.length) continue; xs.push(prevX + 1); data.forEach((d) => d.push(null)); continue; }
    if (p.t < cutoff) continue;
    xs.push(p.t); prevX = p.t;
    keys.forEach((k, i) => { const v = p[k]; data[i].push(typeof v === "number" ? v : null); });
  }
  return { xs, data };
}
