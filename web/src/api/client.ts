import type { Job, Limits, LogLine, Point, Session, Status } from "./types";

const TOKEN_KEY = "risk-admin-token";
export const getToken = (): string | null => { try { return sessionStorage.getItem(TOKEN_KEY); } catch { return null; } };
export const setToken = (t: string | null) => { try { t ? sessionStorage.setItem(TOKEN_KEY, t) : sessionStorage.removeItem(TOKEN_KEY); } catch { /* storage blocked */ } };

export class ApiError extends Error {
  constructor(public kind: string, message: string, public status: number) { super(message); }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    const headers: Record<string, string> = {};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const token = getToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;
    res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError("unreachable", "The backend is not reachable. Check that it is running (python3 -m backend).", 0);
  }
  let data: any = null;
  try { data = await res.json(); } catch { /* non-JSON body */ }
  if (!res.ok) {
    const err = data?.error;
    const message = typeof err === "string" ? err : err?.message ?? `Request failed with status ${res.status}`;
    throw new ApiError(err?.kind ?? (data?.rolled_back ? "rolled_back" : "http"), message, res.status);
  }
  return data as T;
}

export const api = {
  status: () => request<Status>("GET", "/api/status"),
  history: (seconds: number) => request<{ points: (Point | null)[] }>("GET", `/api/history?seconds=${seconds}`),
  logs: (n = 80) => request<{ lines: LogLine[] }>("GET", `/api/logs?n=${n}`),
  limits: () => request<{ config: Status["config"]; limits: Limits }>("GET", "/api/config").then((r) => r.limits),
  putConfig: (patch: unknown) => request<{ ok: boolean; engine_restarted: boolean }>("PUT", "/api/config", patch),
  session: () => request<Session>("GET", "/api/session"),
  login: (token: string) => request<{ ok: boolean; role: string }>("POST", "/api/login", { token }),
  reprice: () => request<{ ok: boolean }>("POST", "/api/engine/reprice", {}),
  engine: (action: "start" | "stop" | "restart") => request<{ ok: boolean }>("POST", `/api/engine/${action}`, {}),
  sim: (command: unknown) => request<{ ok: boolean }>("POST", "/api/sim/command", command),
  submit: <T,>(kind: "price" | "sensitivity" | "scenario", params: Record<string, number>) =>
    request<{ job: Job<T> }>("POST", `/api/${kind}`, params).then((r) => r.job),
  job: <T,>(id: string) => request<{ job: Job<T> }>("GET", `/api/jobs/${id}`).then((r) => r.job),
};

/** Polls a job until it finishes. Resolves with the finished job (status done or error). */
export async function waitForJob<T>(id: string, signal?: AbortSignal): Promise<Job<T>> {
  for (;;) {
    if (signal?.aborted) throw new ApiError("aborted", "cancelled", 0);
    const job = await api.job<T>(id);
    if (job.status !== "running") return job;
    await new Promise((r) => setTimeout(r, 400));
  }
}
