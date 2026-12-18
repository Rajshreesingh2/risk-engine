#!/usr/bin/env bash
# Phase 5: failure tests. Run demo.sh once first.
set -euo pipefail
cd "$(dirname "$0")/.."
run() {   # name, engine options, simulator options
    echo; echo "=== $1 ==="
    ./build/engine --seconds 6 $2 > build/run.log & local pid=$!
    sleep 1
    ./build/sim --count "${4:-4000}" $3 > /dev/null
    wait "$pid"
    tail -n 8 build/run.log
}
run "normal"          ""                 "--rate 1000"
run "heavy loss"      ""                 "--rate 1000 --drop 0.2"
run "bursts"          ""                 "--rate 5000 --burst 2000"   20000
run "stalled worker"  "--stall-ms 3000"  "--rate 1000"

run "feed A dies"     ""                 "--rate 1000 --kill-a-after 2000"

echo; echo "=== kill and restart ==="
./build/sim --count 8000 --rate 1000 > /dev/null & sim=$!
./build/engine --seconds 30 > build/run.log & pid=$!
sleep 2; kill -9 "$pid"; wait "$pid" 2>/dev/null || true
echo "engine killed; restarting"
./build/engine --seconds 4 > build/run.log
wait "$sim"
head -n 3 build/run.log
