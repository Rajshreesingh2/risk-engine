#!/usr/bin/env bash
# Phase 5: show the settings that affect latency. Read-only: changes nothing.
show() { printf '%-22s %s\n' "$1" "$(cat "$2" 2>/dev/null || echo 'not available')"; }
printf '%-22s %s\n' kernel "$(uname -r)"
printf '%-22s %s\n' cpus "$(nproc)"
printf '%-22s %s\n' virtualised "$(systemd-detect-virt 2>/dev/null || echo unknown)"
show "boot options"     /proc/cmdline
show "isolated cpus"    /sys/devices/system/cpu/isolated
show "governor"         /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
show "huge pages"       /sys/kernel/mm/transparent_hugepage/enabled
show "rmem_max"         /proc/sys/net/core/rmem_max
show "busy_poll"        /proc/sys/net/core/busy_poll
