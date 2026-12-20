# Deployment

**Status: not deployed.** This repository was built in a sandbox with no hosting account and no outbound access beyond package registries and GitHub, so no public URL exists. Everything below is configuration and steps for you to run. Nothing here has been executed against a real host, and the Docker image has not been built. Treat the first deploy as a test and use the checklist at the end.

## Architecture

```
browser --HTTPS--> reverse proxy / platform (TLS, HTTP/2, compression)
                       |  plain HTTP, private network
                       v
               python3 -m backend  (stdlib server, port 8080)
                 |  serves web/dist, REST, SSE (/api/stream), /healthz, /readyz
                 |  spawns and supervises:
                 +-- build/sim     (simulated UDP multicast A/B feeds, loopback only)
                 +-- build/engine  (receiver, fast path, repricer, telemetry)  --Unix socket--> backend
                 +-- build/price   (short-lived jobs: price, sensitivity, scenario)
```

One container holds everything. The engine's shared memory and multicast stay inside it and are never exposed to the browser. TLS is terminated by the proxy or platform, not by the Python server. The server is single-instance by design (the engine is a stateful child process): run one replica.

## What the server enforces when it is reachable from outside

It refuses to start (exit code 2) if the listen address is not loopback and any of these is missing: `RISK_ADMIN_TOKEN` (16+ characters) or `RISK_ALLOWED_HOSTS` (the public host name). See `docs/SECURITY.md`.

| Variable | Meaning |
|---|---|
| `RISK_HOST` | Listen address (IP). Container image sets `0.0.0.0`. |
| `PORT` / `RISK_PORT` | Port (default 8080). |
| `RISK_ADMIN_TOKEN` | Admin secret. Visitors without it are read-only viewers. |
| `RISK_ALLOWED_HOSTS` | Comma-separated public host names accepted in the Host header. |
| `RISK_TRUST_PROXY` | `1` behind a proxy so rate limits use `X-Forwarded-For`. Only set it when a proxy you control sets that header. |
| `RISK_PUBLIC_SIM` | `1` lets viewers drive the simulator too (default: admin only). |
| `RISK_LOG` | `off` silences the JSON access log (stderr). |

## Option A: any VPS with Docker (recommended: you control multicast and CPU)

1. Point a DNS A record for your domain at the VPS. Open ports 80 and 443.
2. `cd deploy && printf 'DOMAIN=risk.example.com\nADMIN_TOKEN=%s\nACME_EMAIL=you@example.com\n' "$(openssl rand -base64 24)" > .env`
3. `docker compose up -d --build`
4. Caddy obtains a certificate automatically. Visit `https://risk.example.com`.

## Option B: Render

Not deployed from the environment that produced this repository; the first build may need fixes, so read the build log.

1. Push the repository to GitHub. Create a Render account (sign in with GitHub).
2. New > Web Service > pick the repository. Runtime: **Docker** (Render finds the `Dockerfile` at the repository root). Instance type: **Free** (or Starter for a steady demo).
3. Environment variables (add `RISK_LIVE_FEED` = `coinbase` to stream real BTC prices into the public site instead of the simulator; `RISK_LIVE_ASSET` = `eth` for ETH; see "Live prices in the container" below): `RISK_ADMIN_TOKEN` = a long random value (at least 16 characters; generate one with
   `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`) and `RISK_TRUST_PROXY` = `1`. Keep the token; it is the admin sign-in.
   `RISK_ALLOWED_HOSTS` is filled in from `RENDER_EXTERNAL_HOSTNAME`, which Render sets; set it yourself only for a custom domain.
4. Advanced > Health check path: `/healthz`. Create the service and wait for the Docker build (several minutes: C++ build, then npm).
5. Open the `https://...onrender.com` address. Without the token you are a read-only viewer; sign in with the token for full control.

`deploy/render.yaml` describes the same service as a Render Blueprint if you prefer that route (select it in the Blueprint settings; it is not at the repository root).

Free-instance limits (from Render's documentation, checked December 2026; check the current page): the service spins down after 15 minutes
without traffic and takes about a minute to wake, the filesystem is ephemeral, there is one instance, and instance hours are capped per month.
Render's page does not state the memory or CPU of a free instance. The engine's planned memory is about 35 MiB, but a small shared CPU
will make repricing slower than on your laptop; viewer pricing jobs are capped (see SECURITY.md) for that reason. Without `RISK_LIVE_FEED` the public demo runs the
built-in simulator.

## Option C: Fly.io

`fly launch --no-deploy --copy-config --config deploy/fly.toml`, then `fly secrets set RISK_ADMIN_TOKEN=... RISK_ALLOWED_HOSTS=<app>.fly.dev`, then `fly deploy`. Use one machine.

## Known risks to check on the first deploy

- **Multicast inside a container.** The simulator and engine talk over UDP multicast on loopback. This works on a normal Linux host; some sandboxed runtimes disable multicast on `lo`. If `/readyz` stays 503 with the engine "waiting for market data", this is the first suspect. Check `docker logs`.
- **Cheap shared CPUs.** The engine runs a feed receiver, a fast path, a repricer and a telemetry thread, plus pricing jobs. On one vCPU everything works but latency numbers are not representative and jobs slow the live engine.
- **Server-sent events** need the proxy not to buffer or compress `/api/stream`. The included Caddyfile handles this. For nginx use `proxy_buffering off;` for that path.
- **Memory.** The default engine memory budget is 2 GiB; the compose file limits the container to 1.5 GiB, so lower the engine's budget in Configuration (or raise the container limit) or the engine will refuse to start.

## Post-deploy checklist (do all of these before calling it live)

1. `curl -i https://DOMAIN/healthz` returns 200; `/readyz` returns 200 once the engine is connected.
2. Open the URL in a private window: you should be a Viewer and see live numbers change.
3. Click Reprice now: the "Manual repricings" counter on the Overview increases.
4. As a viewer, confirm Configuration is read-only; `curl -X PUT https://DOMAIN/api/config` returns 401 or 403.
5. Sign in with the token; stop and start the engine; confirm the pages show an honest empty state and recover.
6. Hit `/api/price` with huge path counts as a viewer: it must be refused with a clear limit message.
7. `curl -H 'Host: other.example' http://SERVER_IP:8080/api/status` must be rejected.
8. Run the Playwright suite against your own stack if you wish: it starts its own local servers (`python3 -m unittest web.e2e.test_browser`); it does not test your remote deployment.
9. Record a short screen capture and take screenshots of the deployed pages.

Only after step 9 is the deployment verified. Until then it is configuration, not a running service.

## Live prices in the container

The container starts `scripts/run_public.py`. With `RISK_LIVE_FEED` empty it just runs the backend and its simulator. With `RISK_LIVE_FEED=coinbase`
(or `binance`) it runs the backend without the simulator and `scripts/live_feed.py` as a supervised child, feeding real BTC (or ETH with
`RISK_LIVE_ASSET=eth`) trades to the engine over loopback multicast. Use `coinbase` on US-hosted platforms: Binance refuses US addresses.
`RISK_LIVE_REBASE` (default 40) scales the price so the default book is at the money, and the website says the data is external; the spot it
shows is a rebased level, not the dollar price. See LIVE_DATA.md for what is real (the traded price) and what is not (volatility is an estimate, the rate is a constant).

Tested locally with a fake exchange (`backend/tests/test_run_public.py`): the engine receives the feed and stopping the launcher stops every process. Not tested:
the container on Render, Coinbase's real servers, and loopback multicast inside Render's network. If the site shows a silent feed, check the Render log for the
`live_feed` lines and for `disconnected` errors.

Found on the first Render deploy: the slim runtime image had no CA certificates, so the live feed's TLS connection failed with
`CERTIFICATE_VERIFY_FAILED` and the site showed no data. The Dockerfile now installs `ca-certificates`.
