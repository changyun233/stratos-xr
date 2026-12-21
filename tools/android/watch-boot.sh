#!/system/bin/sh
# Run via live-probe.sh watch. One ADB stream, no extra Wine clients or screenshots.
set -eu
game=$1
boot=$2
root=files/imagefs/home/xuser/.wine/drive_c
cd "$root/users/xuser/AppData/Roaming/Microsoft Flight Simulator 2024"
report=AsoboReport-RunningSession.txt
vfs=VFSTimings.csv

start_ticks() {
    # The comm field may contain spaces and closing parentheses.
    sed 's/^.*) //' "/proc/$game/stat" 2>/dev/null | awk '{print $20}'
}
ticks=$(start_ticks)
test -n "$ticks"
start=$((boot + ticks / $(getconf CLK_TCK)))

memory() {
    # Sum just anonymous RSS and swap, not shared libraries mapped in many clients.
    for p in "$@"; do
        grep -E '^(RssAnon|VmSwap):' "/proc/$p/status" 2>/dev/null || :
    done | awk '/^RssAnon:/{a+=$2} /^VmSwap:/{s+=$2}
                END{if(NR) print int(a/1024), int(s/1024); else print "-", "-"}'
}

echo 'time age_s avail_MiB swap_free_MiB game_anon_MiB game_swap_MiB steam_anon_MiB steam_swap_MiB cpu_ms runnable_ms vfs_done vfs_last_s report_age_s frame cpuset cpus'
while [ "$(start_ticks)" = "$ticks" ]; do
    now=$(date +%s)
    system=$(awk '/^MemAvailable:/{a=$2} /^SwapFree:/{s=$2}
                  END{print int(a/1024),int(s/1024)}' /proc/meminfo)
    usage=$(memory "$game")
    clients=$(ps -A -o PID,NAME | awk '$1 ~ /^[0-9]+$/ && /\\steam(webhelper)?[.]exe$/ {print $1}')
    # Word splitting is intentional, only numeric PIDs come from awk.
    steam=$(memory $clients)
    cpu=$(awk '{print int($1/1000000), int($2/1000000)}' "/proc/$game/schedstat" 2>/dev/null) || break
    mount='- -'
    if [ "$(stat -c %Y "$vfs" 2>/dev/null || echo 0)" -ge "$start" ]; then
        mount=$(awk '/Command list .* in total took/{++n; last=$(NF-1)}
                     END{if(n) print n, last; else print "0 -"}' "$vfs" 2>/dev/null) || mount='- -'
    fi
    frame=-
    age=-
    stamp=$(stat -c %Y "$report" 2>/dev/null || echo 0)
    if [ "$stamp" -ge "$start" ]; then
        age=$((now - stamp))
        frame=$(awk -F= '/^FrameCount=[0-9]+[[:space:]]*$/{print int($2);exit}' "$report" 2>/dev/null) || frame=-
    fi
    group=$(cat "/proc/$game/cpuset" 2>/dev/null) || group=-
    allowed=$(awk '/^Cpus_allowed_list:/{print $2}' "/proc/$game/status" 2>/dev/null) || allowed=-
    [ "$(start_ticks)" = "$ticks" ] || break
    echo "$(date +%T) $((now - start)) $system $usage $steam $cpu $mount $age ${frame:--} ${group:--} ${allowed:--}"
    sleep 5
done
