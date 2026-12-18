// Shapes of what the Python backend returns. The backend derives these from the C++ engine's own telemetry.
export interface Position { strike: number; quantity: number; price: number; delta: number; gamma: number; stderr: number }
export interface FeedStats { packets: number; won: number; gaps: number; old_or_dup: number; last_seq: number; down: boolean; age_ms: number | null }
export interface Bucketed { count: number; total_count: number; p50_us: number | null; p99_us: number | null; p999_us: number | null;
  max_us_since_start: number; mean_us_since_start: number | null; buckets: [number, number][]; bucket_widths_us: number[] }
export interface ThreadInfo { name: string; tid: number; cpu_pct: number; status: "running" | "repricing" | "stalled"; heartbeat_age_ms: number }

export interface Engine {
  pid: number; uptime_s: number; wall_ms: number;
  config: { paths: number; buckets: number; threads: number; memory_budget_mb: number; memory_estimate_mb: number; max_move: number;
    max_age_ms: number; stall_ms: number; group_a: string; group_b: string; port: number; book: { strike: number; quantity: number }[] };
  market: { seq: number; spot: number; vol: number; rate: number; age_ms: number | null };
  risk: { price: number; delta: number; gamma: number; market_version: number; pricing_version: number; reliable: boolean; reason: number;
    reason_text: string; published_age_ms: number; version_lag: number; base_age_ms: number | null; move_pct: number } | null;
  pricing: { last_full_ms: number; last_done_wall_ms: number; manual_requests: number; base_seq: number; base_spot: number; base_vol: number; base_rate: number; running: boolean; running_ms: number; positions: Position[] };
  feeds: { a: FeedStats; b: FeedStats; gaps: number; old_or_dup: number; malformed: number; queue_drops: number; skipped: number; both_silent: boolean };
  queue: { capacity: number; depth: number; high_water: number };
  counters: { repriced: number; published: number; unreliable: number; reprice_errors: number };
  last_error: string | null;
  threads: ThreadInfo[];
  process: { cpu_pct: number; rss_mb: number; peak_rss_mb: number; os_threads: number };
  host: { cpus: number; load1: number; mem_total_mb: number; mem_available_mb: number };
}
export interface Derived {
  throughput: { ticks_per_s: number; packets_per_s: number; repricings_per_s: number; window_s: number } | null;
  latency: Record<"kernel" | "rx" | "fast" | "full" | "publish", Bucketed>;
  window_s: number;
}
export interface Portfolio { value: number | null; delta: number | null; gamma: number | null; delta_notional: number | null;
  positions: (Position & { value: number; delta_total: number; gamma_total: number })[] }
export interface SimStatus { mode: string; seq: number; spot: number; vol: number; rf: number; rate: number; drop: number; dup: number;
  reorder: number; burst: number; tick_move: number; paused: boolean; feed_a: boolean; feed_b: boolean; sent: [number, number]; dropped: [number, number]; send_errors: number }
export type ConnState = "connected" | "starting" | "no_telemetry" | "stopped" | "failed" | "restarting";
export interface Status {
  ts: number;
  connection: { state: ConnState; message: string; engine_pid: number | null; last_telemetry_age_s: number | null; starts: number;
    consecutive_crashes: number; config_error: { t: number; message: string } | null };
  source: { kind: "simulated" | "external"; running?: boolean; label: string };
  sim: SimStatus | null;
  config: { engine: EngineConfig; sim: SimConfig };
  engine: Engine | null; derived: Derived | null; portfolio: Portfolio | null;
}
export interface EngineConfig { paths: number; threads: number; buckets: number; memory_mb: number; max_move_pct: number; max_age_ms: number;
  book: { strike: number; quantity: number }[] }
export interface SimConfig { vol: number; rf: number; tick_move: number; rate: number; drop: number; dup: number; reorder: number; burst: number }
export interface Point { t: number; spot: number; vol: number; rate: number; price: number | null; delta: number | null; gamma: number | null;
  reliable: boolean | null; move_pct: number | null; lag: number | null; ticks_per_s: number | null; fast_p99_us: number | null; cpu_pct: number; rss_mb: number }
export interface Limit { min: number; max: number; integer: boolean }
export interface Limits { engine: Record<string, Limit>; sim: Record<string, Limit>; price: Record<string, Limit>; defaults: { engine: EngineConfig; sim: SimConfig } }

export interface RunResult {
  kind: "pricing_run"; input: { spot: number; vol: number; rate: number; strike: number; maturity: number; dates: number };
  config: { train_paths: number; price_paths: number; buckets: number; threads: number; seed: number; bump: number; tree_steps: number };
  tree: { price: number; delta: number; gamma: number; steps: number; ms: number }; simulate_ms: number;
  runs: { name: string; buckets: number; qr: boolean; price: number; delta: number; gamma: number; stderr: number; ci95: number; price_error: number;
    delta_error: number; gamma_error: number; train_ms: number; price_ms: number; total_ms: number }[];
  convergence: { paths: number; price: number; stderr: number; ci95: number; error: number }[];
  boundary: { time: number[]; tree: (number | null)[]; monte_carlo: (number | null)[] };
  memory: { estimate_mb: number; budget_mb: number; train_matrix_mb: number; price_matrix_mb: number }; hardware_threads: number;
}
export interface SensResult {
  kind: "sensitivity"; input: RunResult["input"]; base: { price: number; delta: number; gamma: number };
  curve: { spot: number[]; price: number[]; delta: number[]; gamma: number[]; approx: number[] };
  moves: { pct: number; spot: number; full: number; approx: number; abs_error: number; rel_error: number }[]; ms: number;
}
export interface Job<T> { id: string; kind: string; params: Record<string, number>; status: "running" | "done" | "error"; started: number;
  finished?: number; engine_running_during_job: boolean; result: T | null; error: { kind: string; message: string } | null }
export interface LogLine { t: number; src: string; stream: string; text: string }

export interface ScenarioResult {
  kind: "scenario"; input: RunResult["input"];
  base: { value: number; positions: { strike: number; quantity: number; value: number }[] };
  grid: { spot_pct: number[]; vol_pts: number[]; pnl: (number | null)[][] };
  scenarios: { name: string; spot_pct: number; vol_pts: number; rate_bp: number; pnl: number | null; by_position: (number | null)[] }[];
  tree_steps: number; ms: number;
}
export interface Session { role: "viewer" | "admin"; auth_required: boolean; public: boolean; sim_controls: boolean; viewer_caps: Record<string, number> | null }
