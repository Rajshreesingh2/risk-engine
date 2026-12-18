# HTTP API

All responses are JSON unless noted. Errors look like `{"error": {"kind": "...", "message": "..."}}`. Roles: **viewer** = anyone, **admin** = Bearer token, **sim** = admin unless `RISK_PUBLIC_SIM=1`.

| Method and path | Role | Purpose |
|---|---|---|
| `GET /healthz` | none | Process is up (200). |
| `GET /readyz` | none | 200 when the engine is connected and reporting, else 503. |
| `GET /api/health` | viewer | Backend summary. |
| `GET /api/status` | viewer | Latest engine telemetry, connection state, simulator state, data source. |
| `GET /api/stream` | viewer | Server-sent events: the same status object, about 4 per second. |
| `GET /api/history?seconds=N` | viewer | Recent samples for charts (null where the engine was not reporting). |
| `GET /api/session` | viewer | Your role, whether auth is required, simulator control availability, viewer caps. |
| `POST /api/login` `{"token": "..."}` | viewer | Validates a token (rate limited). |
| `GET /api/config` | viewer | Current configuration and allowed ranges. |
| `PUT /api/config` | admin | Change engine, book or simulator settings. Engine settings restart the engine; on refusal the previous settings are restored (`rolled_back`). |
| `POST /api/engine/reprice` | viewer | Ask the engine to price the newest market snapshot now (SIGUSR1). Limited to one per 2 s globally. |
| `POST /api/engine/{start,stop,restart}` | admin | Engine lifecycle. |
| `POST /api/sim/command` | sim | `{"cmd": "pause" | "resume" | "reset" | "feed" | "jump", ...}`. |
| `POST /api/price` | viewer (capped) | Start a Longstaff-Schwartz pricing job; returns `{"job": {...}}`. |
| `POST /api/sensitivity` | viewer (capped) | Tree-based price/delta/gamma curve and delta-gamma error table. |
| `POST /api/scenario` | viewer (capped) | Spot by volatility P&L grid and named stress scenarios for the live book. |
| `GET /api/jobs/{id}` | viewer | Poll a job: `status` is `running`, `done` or `error`. |
| `GET /api/logs?n=80` | admin | Recent engine and simulator output. |

Risk state in `status.engine.risk`: `reliable` plus `reason` (0 ok, 1 no full repricing yet, 2 volatility or rate changed, 3 spot moved beyond the limit, 4 repricing too old, 5 dropped tick), `market_version`, `pricing_version`, `version_lag`.
