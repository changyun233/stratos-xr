#!/system/bin/sh
# Read-only, one observation. Never use the cached sensor list as current data.
set -eu
test "$(getprop ro.product.model)" = B3110 || exit 2
printf 'uptime_s '
cut -d ' ' -f 1 /proc/uptime
dumpsys thermalservice | awk '
    /^ *Thermal Status: [0-6][[:space:]]*$/ {print "status", $NF; seen=1}
    END {if (!seen) print "status unknown"}'
dumpsys power | awk -F= '
    /^[[:space:]]*mWakefulness=/ && !wake++ {print "wakefulness", $2}
    /^[[:space:]]*mStayOn=/ && !stay++ {print "stay_on", $2}
    /^[[:space:]]*mIsPowered=/ && !power++ {print "powered", $2}
    /^[[:space:]]*mPlugType=/ && !plug++ {print "plug_type", $2}'
ps -A -o NAME | awk '
    /^com[.]winlator([.:]|$)/ {winlator=winlator (winlator ? "," : "") $1}
    tolower($1) ~ /^(wine(server|64)?(-preloader)?|steam[.]exe|flightsimulator([.]exe)?)$/ {
        workload=workload (workload ? "," : "") $1
    }
    END {
        print "winlator_processes", (winlator ? winlator : "none")
        print "workload_processes", (workload ? workload : "none")
    }'
for zone in /sys/class/thermal/thermal_zone*; do
    read -r name 2>/dev/null < "$zone/type" || continue
    case "$name" in
        box_skin_total_max|HMD_skin_total_max|cpu-virt-max|cpu-copro-max)
            if read -r value 2>/dev/null < "$zone/temp"; then
                printf '%s_mC %s\n' "$name" "$value"
            fi ;;
    esac
done
for index in 5 6; do
    dir=/sys/devices/system/cpu/cpu$index/cpufreq
    if read -r cap 2>/dev/null < "$dir/scaling_max_freq"; then
        printf 'cpu%s_cap_kHz %s\n' "$index" "$cap"
    fi
done
