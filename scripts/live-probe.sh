#!/usr/bin/env bash
# Query the same prefix and desktop as the running title.
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:-window}" in
    window) exe=StratosWindow.exe; report=window.txt ;;
    focus) exe=StratosFocus.exe; report=window.txt ;;
    center-vr) exe=StratosCenterVR.exe; report=window.txt ;;
    toggle-vr) exe=StratosToggleVR.exe; report=window.txt ;;
    press-start) exe=StratosPressStart.exe; report=window.txt ;;
    press-continue) exe=StratosPressContinue.exe; report=window.txt ;;
    normal-close) exe=StratosCloseProof.exe; report=close-proof.txt ;;
    mirror-small) exe=StratosMirror.exe; report=mirror.txt ;;
    mirror-restore) exe=StratosRestore.exe; report=mirror.txt ;;
    sm67) exe=StratosSM67.exe; report=sm67.txt ;;
    progress|watch|foreground) exe= ;;
    *) echo 'Usage: scripts/live-probe.sh ACTION [SERIAL] [WINE_PID for normal-close]' >&2; exit 2 ;;
esac
close_pid=
if [[ $exe == StratosCloseProof.exe ]]; then
    close_pid=${3:-}
    [[ $close_pid =~ ^[1-9][0-9]{0,9}$ ]] || { echo 'normal-close requires the verified Wine game PID' >&2; exit 2; }
fi
serial=${2:-$(adb get-serialno)}
device=(adb -s "$serial")
pid=$("${device[@]}" shell -T ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ { print $1 }')
[[ $pid =~ ^[0-9]+$ ]] || { echo "Expected one running MSFS 2024 process" >&2; exit 1; }
# The script is sent on stdin to avoid a second round of command-line quoting.
app=(shell -T run-as com.winlator.cmod)
base=files/imagefs/home/xuser/.wine/drive_c/stratos-xr
"${device[@]}" "${app[@]}" sh -ec "'test -s $base/MSFS2024.build && test -r /proc/$pid/maps && grep -q libmap_merge_shim.so /proc/$pid/maps'"
if [[ ${1:-window} == foreground ]]; then
    "${device[@]}" shell -T sh -es "$pid" < tools/android/window-focus.sh
    exit
fi
if [[ $exe == StratosCenterVR.exe || $exe == StratosToggleVR.exe || $exe == StratosPressStart.exe || $exe == StratosPressContinue.exe || $exe == StratosMirror.exe || $exe == StratosRestore.exe || $exe == StratosCloseProof.exe ]]; then
    "${device[@]}" "${app[@]}" sh -es <<'GUARD'
cd files/imagefs/home
test "$(readlink xuser)" = ./xuser-4
test -f xuser-4/.stratos-ui-test
cd xuser-4/.wine
test "$(readlink dosdevices/d:)" = ../stratos-drive-d
test -f drive_c/stratos-xr/vr/.verified || test -f drive_c/stratos-xr/vr/.verified-stratos
if ps -A -o NAME | grep -Eiq '(hello_xr|Handshake)[.]exe$'; then exit 1; fi
GUARD
fi
if [[ -z $exe ]]; then
    # Read the active prefix, including a separately provisioned UI test session.
    # Guest reports are snapshots. Sample CPU and streamed data independently.
    # /proc/stat is readable to adb shell but unavailable to the application.
    boot=$("${device[@]}" shell -T "grep '^btime ' /proc/stat" | awk '{print $2}')
    [[ $boot =~ ^[0-9]+$ ]] || { echo 'Cannot read system boot time' >&2; exit 1; }
    if [[ $1 == watch ]]; then
        # Stream to the host so a low-memory kill cannot erase the final samples.
        exec "${device[@]}" "${app[@]}" sh -es "$pid" "$boot" < tools/android/watch-boot.sh
    fi
    "${device[@]}" "${app[@]}" sh -es "$pid" "$boot" <<'PROGRESS'
date
grep -E '^(MemAvailable|SwapFree):' /proc/meminfo
grep -E '^(VmRSS|RssAnon|VmSwap|Threads):' "/proc/$1/status"
awk '{print "Main thread CPU time (ms):",int($1/1000000)
      print "Main thread runnable wait (ms):",int($2/1000000)}' "/proc/$1/schedstat"
# Previous reports survive a relaunch until the corresponding subsystem starts.
# Remove pid and the parenthesized comm (which can contain spaces) before taking
# field 22, the process start time in clock ticks since boot.
ticks=$(getconf CLK_TCK)
start=$(sed 's/^.*) //' "/proc/$1/stat" | awk -v boot="$2" -v hz="$ticks" '{printf "%.0f", boot + int($20/hz)}')
test -n "$start"
echo "Game process age (s): $(($(date +%s) - start))"
current_file() {
    test -f "$1" && test "$(stat -c %Y "$1")" -ge "$start"
}
printf 'Scheduling group: '
cat "/proc/$1/cpuset"
grep '^Cpus_allowed_list:' "/proc/$1/status"
log=files/imagefs/home/xuser/.wine/drive_c/stratos-xr/msfs-vkd3d.log
if current_file "$log" && grep -Eq 'err:.*vr (= )?-4([^0-9]|$)' "$log"; then
    echo "VK_ERROR_DEVICE_LOST in this launch. Check GPU errors before retrying."
fi
fex_config=$(tr '\000' '\n' < "/proc/$1/environ" | sed -n 's|^FEX_APP_CONFIG=C:/stratos-xr/||p')
case "$fex_config" in
    fex-window.json) cache=fex-msfs ;;
    fex-short.json) cache=fex-short ;;
    fex-compact.json) cache=fex-compact ;;
    fex-view.json) cache=fex-view ;;
    fex-reuse.json) cache=fex-reuse ;;
    *) cache= ;;
esac
fex=files/imagefs/home/xuser/.wine/drive_c/stratos-xr/$cache
if test -n "$cache" && test -d "$fex"; then
    du -sk "$fex" | awk '{print "FEX cache (including index):", $1, "KiB"}'
fi
cache_dir=vkd3d-cache
if tr '\000' '\n' < "/proc/$1/environ" | grep -Fxq 'VKD3D_SHADER_CACHE_PATH=C:\stratos-xr\vkd3d-spirv'; then
    cache_dir=vkd3d-spirv
fi
cache=files/imagefs/home/xuser/.wine/drive_c/stratos-xr/$cache_dir/vkd3d-proton.FlightSimulator2024.exe.cache
for f in "$cache" "$cache.write"; do
    if test -f "$f"; then echo "$cache_dir/${f##*/} $(wc -c < "$f") bytes"; fi
done
dir="files/imagefs/home/xuser/.wine/drive_c/users/xuser/AppData/Roaming/Microsoft Flight Simulator 2024"
test -d "$dir" || exit 0
cd "$dir"
for f in ROLLINGCACHE.CCC Packages/StreamedPackages; do
    if test -e "$f"; then du -sk "$f" | awk '{print $2, $1, "KiB allocated"}'; fi
done
if current_file VFSTimings.csv; then
    wc -c VFSTimings.csv
    awk '/Command list .* in total took/{++n; last=$(NF-1); at=$1}
         END{if(n) print "Completed VFS lists:", n, "last (s):", last, "game clock:", at}' VFSTimings.csv
    echo "VFS file age (s): $(($(date +%s) - $(stat -c %Y VFSTimings.csv)))"
else
    echo "Waiting for this process to write VFSTimings.csv"
fi
report=AsoboReport-RunningSession.txt
if current_file "$report" && test -s "$report"; then
    echo "Game report age (s): $(($(date +%s) - $(stat -c %Y "$report")))"
    grep -E '^(Where|FrameCount|TimeSpentRunningMs|LastStates|ExitApp)=' "$report" | cut -c1-160
fi
PROGRESS
    exit 0
fi
[[ -s build/$exe ]] || { echo "Build $exe with scripts/build-probe.sh first" >&2; exit 1; }
"${device[@]}" "${app[@]}" sh -ec "'umask 077; cat > $base/$exe.tmp && mv -f $base/$exe.tmp $base/$exe'" <"build/$exe"
extra=()
if [[ -n $close_pid ]]; then extra=("$close_pid"); fi
"${device[@]}" "${app[@]}" sh -es "$pid" "$exe" "$report" "${extra[@]}" <<'DEVICE'
dir="$PWD/files/imagefs"
proton="$PWD/files/contents/Proton/11.0-2-arm64ec-7"
shim=$(grep -m1 libmap_merge_shim.so /proc/"$1"/maps | sed -E 's/.* (\/data\/app\/.*libmap_merge_shim.so)$/\1/')
test -f "$shim"
# Wine clients must use the running server's synchronization mode.
esync=0
fsync=0
tr '\000' '\n' < /proc/"$1"/environ | grep -qx WINEESYNC=1 && esync=1
tr '\000' '\n' < /proc/"$1"/environ | grep -qx WINEFSYNC=1 && fsync=1
cd "$dir"
base=home/xuser/.wine/drive_c/stratos-xr
cache_dir=vkd3d-cache
disabled=VK_EXT_fragment_shader_interlock
if test "$2" = StratosSM67.exe; then
    # Use the same cache mode as the active game. Never copy arbitrary guest
    # environment values into the test process.
    if tr '\000' '\n' < /proc/"$1"/environ | grep -Fxq 'VKD3D_SHADER_CACHE_PATH=C:\stratos-xr\vkd3d-spirv'; then
        test -f home/xuser/.stratos-ui-test
        disabled=$disabled,VK_EXT_shader_module_identifier
        tr '\000' '\n' < /proc/"$1"/environ | grep -Fxq "VKD3D_DISABLE_EXTENSIONS=$disabled"
        cache_dir=vkd3d-spirv
    fi
    test ! -L "$base/$cache_dir"
    mkdir -p "$base/$cache_dir"
fi
: > "$base/$3"
result=0
env LD_LIBRARY_PATH="$dir/usr/lib:/system/lib64" \
    LD_PRELOAD="$dir/usr/lib/libandroid-sysvshm.so:$dir/usr/lib/libevshim.so:$shim" \
    HOME="$dir/home/xuser" USER=xuser TMPDIR="$dir/usr/tmp" WINEPREFIX="$dir/home/xuser/.wine" \
    PREFIX="$dir/usr" PATH="$proton/bin:$dir/usr/bin:/system/bin" FONTCONFIG_PATH="$dir/usr/etc/fonts" \
    WINEESYNC="$esync" WINEFSYNC="$fsync" WINEDEBUG=-all HODLL=libwow64fex.dll \
    ANDROID_SYSVSHM_SERVER="$dir/usr/tmp/.sysvshm/SM0" DISPLAY=:0 WINE_NO_DUPLICATE_EXPLORER=1 \
    PROTON_DISABLE_LSTEAMCLIENT=1 'DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120' \
    VK_ICD_FILENAMES="$dir/usr/share/vulkan/icd.d/wrapper_icd.aarch64.json" \
    VKD3D_CONFIG=no_upload_hvv VKD3D_SHADER_CACHE_PATH="C:\\stratos-xr\\$cache_dir" VKD3D_FEATURE_LEVEL=12_1 \
    VKD3D_DISABLE_EXTENSIONS="$disabled" \
    VKD3D_SHADER_MODEL=6_7 VKD3D_DEBUG=info TU_DEBUG=noconform \
    "$proton/bin/wine" "C:\\stratos-xr\\$2" ${4:+"$4"} >"$base/$3.log" 2>&1 || result=$?
cat "$base/$3"
if test "$2" = StratosFocus.exe; then grep -qx gameFocused=yes "$base/$3" || exit 1; fi
if test "$2" = StratosCenterVR.exe; then grep -q '^Shift sent' "$base/$3" || exit 1; fi
if test "$2" = StratosToggleVR.exe; then grep -q '^Ctrl+Tab sent' "$base/$3" || exit 1; fi
if test "$2" = StratosPressStart.exe; then grep -q '^Start sent' "$base/$3" || exit 1; fi
test -s "$base/$3"
exit "$result"
DEVICE
