#!/system/bin/sh
# One explicit user action. Never steal focus from another app or a system dialog.
set -eu
pid=$1
task=$(dumpsys activity activities | sed -nE 's/.*topResumedActivity=.* u0 com\.winlator\.cmod\/\.XServerDisplayActivity t([0-9]+)\}.*/\1/p')
case "$task" in ''|*[!0-9]*) echo "No unique resumed window" >&2; exit 1 ;; esac
focus=$(dumpsys window displays | sed -nE 's/.*mCurrentFocus=Window\{[^ ]+ u0 ([^ }]+)\}.*/\1/p')
case "$focus" in
    com.winlator.cmod/com.winlator.cmod.XServerDisplayActivity) ;;
    com.picoxr.systemui/com.picoxr.systemui.dock.DockActivity|com.picoxr.launcher/.MainActivity|com.picoxr.launcher/com.picoxr.launcher.MainActivity)
        ps -A -o PID,NAME | awk -v pid="$pid" '$1==pid && /MSFS2024.*FlightSimulator2024[.]exe$/ {found=1} END {exit !found}'
        am task focus "$task"
        sleep 1
        ;;
    *) echo "Leaving current focus unchanged" >&2; exit 1 ;;
esac
run-as com.winlator.cmod cat "/proc/$pid/cpuset"
run-as com.winlator.cmod grep '^Cpus_allowed_list:' "/proc/$pid/status"
