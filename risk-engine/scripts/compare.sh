#!/usr/bin/env bash
# Before/after comparison for tuning. Usage: scripts/compare.sh [rx_cpu fast_cpu]
set -euo pipefail
cd "$(dirname "$0")/.."
rx=${1:-0}; fast=${2:-1}
for setup in "baseline:" "pinned:--rx-cpu $rx --fast-cpu $fast" "pinned+busy:--rx-cpu $rx --fast-cpu $fast --busy 1"; do
    name=${setup%%:*}; opts=${setup#*:}
    for trial in 1 2 3; do
        ./build/engine --seconds 12 $opts > build/run.log & pid=$!
        sleep 1
        ./build/sim --count 20000 --rate 2000 > /dev/null
        wait "$pid"
        echo "$name #$trial  $(grep 'fast risk' build/run.log)"
    done
done
