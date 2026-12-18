#!/usr/bin/env bash
# Build, test, then run the engine against a faulty feed.
set -euo pipefail
cd "$(dirname "$0")/.."
cmake -S . -B build > /dev/null
cmake --build build -j > /dev/null
./build/tests
./build/engine --seconds 8 &
engine=$!
trap 'kill "$engine" 2>/dev/null || true' EXIT
sleep 1
./build/sim --count 6000 --rate 1000 --drop 0.02 --dup 0.01 --reorder 0.01 --record build/feed.bin
wait "$engine"
