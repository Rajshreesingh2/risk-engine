#!/usr/bin/env bash
# Restart the engine if it crashes. Recovery works because each packet is a full snapshot.
cd "$(dirname "$0")/.."
while true; do
    ./build/engine --seconds 86400 "$@" && break
    echo "$(date -Is) engine exited with $?, restarting" >&2
    sleep 1
done
