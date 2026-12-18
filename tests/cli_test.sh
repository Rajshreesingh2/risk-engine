#!/usr/bin/env bash
# Every bad option must be refused at once with exit code 1; good ones must work.
# Usage: tests/cli_test.sh path/to/build
build=${1:-build}
fail=0
bad() {                       # the command must exit with 1 (a hang or a crash also fails)
    timeout 10 "$@" > /dev/null 2>&1
    code=$?
    if [ "$code" -ne 1 ]; then echo "FAIL (exit $code, wanted 1): $*"; fail=1; fi
}
good() {
    timeout 20 "$@" > /dev/null 2>&1
    code=$?
    if [ "$code" -ne 0 ]; then echo "FAIL (exit $code, wanted 0): $*"; fail=1; fi
}
e="$build/engine"; s="$build/sim"; m="$build/monitor"
for args in "--bogus 1" "--seconds" "--seconds -1" "--seconds 0" "--seconds 1e9" "--seconds nan" "--seconds abc"
do bad $e $args; done
for args in "--port 0" "--port 65535" "--port 70000" "--port 3.5" "--rx-cpu 5000" "--rx-cpu -2" "--fast-cpu 1.5" \
            "--busy 2" "--mlock 2" "--stall-ms -1" "--stall-ms 99999" "--max-move 0" "--max-move 0.9" \
            "--max-age-ms 0" "--paths 10" "--paths 1e9" "--threads 0" "--threads 1000" "--rcvbuf 10" \
            "--batch 0" "--batch 65" "--book abc" "--book 40:x" "--book -5" "--book 0" "--book ," \
            "--group 10.0.0.1" "--group nonsense" "--group-b 192.168.1.1" "--iface 999.1.1.1" "--iface x"
do bad $e $args; done
for args in "--memory-mb 4" "--memory-mb 1.5" "--memory-mb abc" "--buckets 0" "--buckets 101" "--buckets 2.5" \
            "--telemetry-ms 10" "--telemetry-ms 99999" "--telemetry-socket" "--paths 10000000 --threads 64 --memory-mb 64" \
            "--telemetry-socket $(printf 'x%.0s' $(seq 1 200))"
do bad $e $args; done
for args in "--vol 0" "--vol 5" "--rf 2" "--tick-move 1" "--spot 0" "--continuous 2" "--control-stdin 1" \
            "--continuous 1 --record /tmp/x.bin" "--continuous 1 --replay /tmp/x.bin" "--continuous 1 --kill-a-after 2"
do bad $s $args; done
for args in "run spot=-1" "run bogus=1" "run spot" "run spot=36 spot=37" "run dates=2.5" "run buckets=0" "run train_paths=10" \
            "run train_paths=10000000 price_paths=10000000 dates=400" "run memory_mb=16 train_paths=1000000" \
            "sensitivity span=0.9" "sensitivity points=2" "sensitivity bogus=1" \
            "scenario book=" "scenario book=abc" "scenario book=40:0" "scenario book=-3:1" "scenario bogus=1" "scenario tree_steps=5"
do bad $build/price $args; done
for args in "--count 0" "--count -5" "--count 1.5" "--rate 0" "--rate 1e9" "--drop 1.5" "--dup -0.1" "--reorder 2" \
            "--burst 0" "--seed -1" "--kill-a-after -3" "--port 0" "--group 10.0.0.1" "--iface nonsense" \
            "--replay /nonexistent/file" "--record /nonexistent/dir/feed.bin --count 5"
do bad $s $args; done
for args in "--seconds abc" "--seconds 0" "--seconds -3" "--bogus 1" "--seconds"
do bad $m $args; done
tmp=$(mktemp); printf 'junk' > "$tmp"; bad $s --replay "$tmp"; rm -f "$tmp"
good $e --seconds 0.3 --paths 1000
good $build/price greeks train_paths=2000 price_paths=2000 repeats=2 tree_steps=200
for bp in "repeats=1" "repeats=99" "dates=0" "vol=-1" "bogus=1" "price_paths=10"; do bad $build/price greeks $bp; done
bad $e --shm-name ../x --seconds 0.3
bad $e --shm-name nonsense --seconds 0.3
good $e --shm-name /cli_test_instance --seconds 0.3 --paths 1000
good $s --count 5 --rate 1000
good $m --seconds 1
good $build/price run train_paths=2000 price_paths=2000 threads=1 tree_steps=200
good $build/price sensitivity points=5 tree_steps=200
good $build/price scenario book=36:1,40:-2 tree_steps=200
good $e --seconds 0.3 --paths 1000 --buckets 4 --memory-mb 64 --telemetry-ms 50 --telemetry-socket /nonexistent/tel.sock
[ "$fail" -eq 0 ] && echo "command-line checks passed"
exit $fail
