import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./client";
import type { Point, Status } from "./types";

export type Phase = "loading" | "live" | "backend_down";
interface Live { status: Status | null; phase: Phase; history: (Point | null)[]; lastUpdate: number }

const LiveContext = createContext<Live>({ status: null, phase: "loading", history: [], lastUpdate: 0 });
export const useLive = () => useContext(LiveContext);

const MAX_POINTS = 1800;

export function pointFrom(s: Status): Point | null {
  const e = s.engine;
  if (!e) return null;
  return {
    t: s.ts, spot: e.market.spot, vol: e.market.vol, rate: e.market.rate, price: e.risk?.price ?? null, delta: e.risk?.delta ?? null,
    gamma: e.risk?.gamma ?? null, reliable: e.risk?.reliable ?? null, move_pct: e.risk?.move_pct ?? null, lag: e.risk?.version_lag ?? null,
    ticks_per_s: s.derived?.throughput?.ticks_per_s ?? null, fast_p99_us: s.derived?.latency.fast.p99_us ?? null,
    cpu_pct: e.process.cpu_pct, rss_mb: e.process.rss_mb,
  };
}

/** One server-sent-event stream for the whole app. If the stream stalls for 4 s the app says so instead of freezing. */
export function LiveProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [phase, setPhase] = useState<Phase>("loading");
  const [history, setHistory] = useState<(Point | null)[]>([]);
  const [lastUpdate, setLast] = useState(0);
  const lastRef = useRef(0);

  useEffect(() => {
    let cancelled = false;
    api.history(600).then((h) => { if (!cancelled) setHistory((cur) => (cur.length ? cur : h.points)); }).catch(() => {});
    const es = new EventSource("/api/stream");
    es.addEventListener("state", (ev) => {
      const s = JSON.parse((ev as MessageEvent).data) as Status;
      lastRef.current = Date.now();
      setLast(lastRef.current);
      setStatus(s);
      setPhase("live");
      setHistory((h) => {
        const p = pointFrom(s);
        const prev = h[h.length - 1];
        if (!p) return prev === null ? h : [...h.slice(-MAX_POINTS), null];   // a gap while the engine is away
        if (prev && p.t - prev.t < 200) return h;
        return [...h.slice(-MAX_POINTS), p];
      });
    });
    const watchdog = setInterval(() => {
      if (lastRef.current && Date.now() - lastRef.current > 4000) setPhase("backend_down");
    }, 1000);
    es.onerror = () => { if (!lastRef.current) setPhase("backend_down"); };
    return () => { cancelled = true; es.close(); clearInterval(watchdog); };
  }, []);

  const value = useMemo(() => ({ status, phase, history, lastUpdate }), [status, phase, history, lastUpdate]);
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>;
}
