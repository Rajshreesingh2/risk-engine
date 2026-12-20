# Multi-stage build: C++ engine, web app, then a small Python runtime.
# NOT BUILT OR RUN in the environment that produced this repository (no Docker daemon there). Build it yourself first: docker build -t risk-engine .
FROM ubuntu:24.04 AS cpp
RUN apt-get update && apt-get install -y --no-install-recommends g++ cmake make && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY CMakeLists.txt ./
COPY include include
COPY src src
COPY tests tests
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j --target engine sim price

FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends python3 libstdc++6 ca-certificates && rm -rf /var/lib/apt/lists/* \
    && useradd --system --create-home --uid 10001 risk
WORKDIR /app
COPY --from=cpp /src/build/engine /src/build/sim /src/build/price /app/build/
COPY --from=web /web/dist /app/web/dist
COPY backend /app/backend
COPY scripts/run_public.py scripts/live_feed.py /app/scripts/
USER risk
ENV RISK_HOST=0.0.0.0 PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
# RISK_ADMIN_TOKEN and RISK_ALLOWED_HOSTS are required when RISK_HOST is not loopback; the server refuses to start without them.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python3 -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=4).status==200 else 1)"
# Starts the backend; with RISK_LIVE_FEED=coinbase (or binance) it also starts the live BTC/ETH price feed instead of the simulator.
CMD ["python3", "scripts/run_public.py"]
