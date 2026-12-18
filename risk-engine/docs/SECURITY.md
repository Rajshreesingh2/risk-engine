# Security model

Scope: the web backend (`backend/`) in front of the engine. The C++ engine itself is not network-facing except for its multicast receive socket inside the host.

## Roles
- **Viewer** (no token): read everything, run bounded pricing jobs, request one repricing. Cannot change configuration, start or stop the engine, read process logs, or drive the simulator (unless `RISK_PUBLIC_SIM=1`).
- **Admin** (Bearer token = `RISK_ADMIN_TOKEN`): everything, including `PUT /api/config`, engine start/stop/restart, logs and simulator commands.
- With no token configured and a loopback listen address (local development), the server is fully open and the UI says "Local: full control".

## Controls
| Control | Detail |
|---|---|
| Startup refusal | Non-loopback listen without a 16+ character token and `RISK_ALLOWED_HOSTS` exits with code 2. |
| Token comparison | `hmac.compare_digest`; token is read from the `Authorization: Bearer` header only. The browser keeps it in `sessionStorage`, so it is cleared when the tab closes. |
| Failed sign-in limit | 10 failures per client per 60 s, then 429 with `Retry-After`. |
| Host and Origin checks | Host header must be loopback or in `RISK_ALLOWED_HOSTS`; cross-origin state-changing requests are rejected. |
| Rate limits | Sliding window per client; bounded table; one manual repricing per 2 s globally. |
| Job caps for viewers | Paths 200,000; tree steps 5,000; threads 2; memory 512 MiB; dates 120; buckets 30; points 61. One active job per kind. Jobs run in separate processes with timeouts. |
| Stream limits | 32 concurrent SSE streams total, 4 per client. |
| Connection limits | 64 concurrent connections (503 beyond), 30 s socket timeout. |
| Headers | CSP, X-Frame-Options, X-Content-Type-Options, Referrer-Policy; HSTS when exposed. |
| Logging | One JSON line per request on stderr (time, client, method, path, status, role, duration); tokens are never logged. |
| Memory budget | The engine and every job refuse configurations that would exceed their memory budget instead of being killed. |
| Isolation | Shared memory and multicast stay inside the host; the browser only sees JSON over HTTP. |

## Not covered (be honest about these)
- **TLS** is the proxy's job. Do not expose port 8080 directly to the internet.
- **Single shared admin token**, no user accounts, no token rotation UI, no audit trail beyond the access log. Rotate by changing the environment variable and restarting.
- Rate limiting is in-process and per-instance; it is a guard against accidents and light abuse, not a defence against a determined DDoS. Use the platform's or a CDN's protection for that.
- The container runs as an unprivileged user with a read-only root file system in the compose file, but there has been no external security review or penetration test.
- Dependencies: the backend uses only the Python standard library; the frontend dependencies are listed in `web/package-lock.json`. Run `npm audit` before deploying.
