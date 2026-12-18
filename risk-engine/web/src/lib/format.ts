const nf = (min: number, max: number) => new Intl.NumberFormat("en-US", { minimumFractionDigits: min, maximumFractionDigits: max });
const cache = new Map<string, Intl.NumberFormat>();
const fmt = (min: number, max: number) => { const k = `${min}.${max}`; let f = cache.get(k); if (!f) { f = nf(min, max); cache.set(k, f); } return f; };

export const DASH = "–";
const ok = (v: number | null | undefined): v is number => typeof v === "number" && Number.isFinite(v);

export function num(v: number | null | undefined, digits = 2): string { return ok(v) ? fmt(digits, digits).format(v).replace("-", "−") : DASH; }
export function int(v: number | null | undefined): string { return ok(v) ? fmt(0, 0).format(Math.round(v)).replace("-", "−") : DASH; }
export function signed(v: number | null | undefined, digits = 2): string {
  if (!ok(v)) return DASH;
  const s = num(Math.abs(v), digits);
  return v < 0 ? `−${s}` : v > 0 ? `+${s}` : s;
}
export function pct(v: number | null | undefined, digits = 2): string { return ok(v) ? `${signed(v, digits)}%` : DASH; }
/** Latency in microseconds, shown in the unit that keeps three significant figures readable. */
export function micros(us: number | null | undefined): string {
  if (!ok(us)) return DASH;
  if (us >= 1e6) return `${num(us / 1e6, 2)} s`;
  if (us >= 1e3) return `${num(us / 1e3, us >= 1e4 ? 1 : 2)} ms`;
  return `${num(us, us >= 100 ? 0 : 1)} µs`;
}
export function millis(ms: number | null | undefined): string {
  if (!ok(ms)) return DASH;
  return ms >= 1000 ? `${num(ms / 1000, 2)} s` : ms >= 10 ? `${num(ms, 0)} ms` : `${num(ms, 1)} ms`;
}
export function duration(sec: number | null | undefined): string {
  if (!ok(sec)) return DASH;
  const s = Math.floor(sec);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : m ? `${m} min ${s % 60} s` : `${s} s`;
}
export function megabytes(mb: number | null | undefined): string {
  if (!ok(mb)) return DASH;
  return mb >= 1024 ? `${num(mb / 1024, 2)} GiB` : `${num(mb, 0)} MiB`;
}
export function clock(ms: number): string {
  return new Date(ms).toLocaleTimeString("en-GB", { hour12: false });
}
export const tone = (v: number | null | undefined): "pos" | "neg" | "" => (!ok(v) || v === 0 ? "" : v > 0 ? "pos" : "neg");
