#!/system/bin/sh
# adb shell -T sh -s <pid> < tools/android/watch-window-pressure.sh
# Android system counters. ADB shell cannot read PSI on every PICO build.
set -eu
pid=$1
case "$pid" in ""|*[!0-9]*) exit 2;; esac
identity() {
    ps -A -o PID,NAME | awk -v p="$pid" '$1==p && /MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}'
}
test "$(identity)" = "$pid" || exit 1
echo "uptime_s available_kib swapfree_kib anon_kib shmem_kib gfx_total_kib gfx_system_kib gpu_only_kib refault_file refault_anon swapin swapout majfault scan_direct steal_direct allocstall"
# Sample one global snapshot per second. Stop on exit, independent of VM counters.
while test -d "/proc/$pid"; do
    awk '
      function val(key) {return key in m ? m[key] : "-"}
      FILENAME=="/proc/uptime" {ts=$1;next}
      {sub(/:$/,"",$1); m[$1]=$2}
      /^allocstall(_[[:alnum:]]+)? / {stall+=$2;known=1}
      END {print ts,val("MemAvailable"),val("SwapFree"),val("AnonPages"),val("Shmem"),
            val("GfxTotal"),val("GfxSystem"),val("GfxGpuMapOnly"),
            val("workingset_refault_file"),val("workingset_refault_anon"),
            val("pswpin"),val("pswpout"),val("pgmajfault"),
            val("pgscan_direct"),val("pgsteal_direct"),known?stall:"-"}' /proc/uptime /proc/meminfo /proc/vmstat
    sleep 1
done
