import type { Limit } from "../api/types";

export function check(value: string, lim?: Limit): string | null {
  if (value.trim() === "") return "Required";
  const v = Number(value);
  if (!Number.isFinite(v)) return "Enter a number";
  if (lim) {
    if (lim.integer && !Number.isInteger(v)) return "Whole numbers only";
    if (v < lim.min || v > lim.max) return `Between ${lim.min} and ${lim.max}`;
  }
  return null;
}

interface Props { id: string; label: string; value: string; onChange: (v: string) => void; limit?: Limit; hint?: string; step?: string }
export function NumberField({ id, label, value, onChange, limit, hint, step = "any" }: Props) {
  const error = check(value, limit);
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input id={id} type="number" inputMode="decimal" step={step} value={value} onChange={(e) => onChange(e.target.value)} aria-invalid={error !== null} aria-describedby={`${id}-h`} />
      <div id={`${id}-h`} className={`hint ${error ? "err" : ""}`}>{error ?? hint ?? (limit ? `${limit.min} to ${limit.max}` : "")}</div>
    </div>
  );
}
