#!/usr/bin/env bash
# Build everything and start the website: backend + engine + simulator on http://127.0.0.1:8080
set -euo pipefail
cd "$(dirname "$0")/.."
cmake -S . -B build >/dev/null && cmake --build build -j
if [ ! -f web/dist/index.html ]; then (cd web && npm install && npm run build); fi
exec python3 -m backend --port "${PORT:-8080}"
