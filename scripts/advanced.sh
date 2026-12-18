#!/usr/bin/env bash
# Book of options, two lossy feeds and the live monitor. Run demo.sh once first.
set -euo pipefail
cd "$(dirname "$0")/.."
./build/engine --seconds 8 --book "36:1,40:2,44:-1" --paths 10000 --threads 2 > build/run.log & engine=$!
./build/monitor --seconds 11 & monitor=$!
trap 'kill "$engine" "$monitor" 2>/dev/null || true' EXIT
sleep 1
./build/sim --count 6000 --drop 0.1
wait "$engine" "$monitor"
tail -n 7 build/run.log
