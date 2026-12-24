"""Opt-in B3110 Direct scheduling experiment for the debuggable APK."""
import secrets
import shlex
import subprocess
import time

# Leave the X server, Android display and XR lifecycle in the APK. Run the
# entire Wine tree together, never a second client against the APK's server.
HOLD = """unset LD_PRELOAD LD_LIBRARY_PATH
d=home/xuser-4/prime-SESSION
echo $$ >"$d.pid"
for i in $(/system/bin/seq 30); do
    test -f "$d.done" && break
    test -f "$d.ready" && break
    /system/bin/sleep 1
done
while test -f "$d.ready" && ! test -f "$d.done"; do
    /system/bin/sleep 1
done
/system/bin/rm -f "$d.pid" "$d.ready" "$d.done" "$d.sh"
"""

# Do not send guest environment values to the PC, the command line or logs.
# Read the APK's initial environment, preserving spaces and literal quotes.
LAUNCH = r"""
cd files/imagefs
d=home/xuser-4/prime-SESSION
test "$(cat "$d.pid")" = "HOLDER"
test "$(tr '\000' ' ' </proc/HOLDER/cmdline)" = "/system/bin/sh $d.sh "
trap '/system/bin/touch "$d.done"' EXIT
test "$(readlink -f home/xuser)" = "$PWD/home/xuser-4"
! pidof wineserver >/dev/null || exit 1
test "$(awk '/^Cpus_allowed_list:/ {print $2}' /proc/self/status)" = 0-7
/system/bin/touch "$d.ready"
TURBO_BG
/system/bin/env -i /system/bin/sh -ec 'REPLAY' </dev/null >/dev/null 2>&1
"""
TURBO = r"""(
while test -f "$d.ready" && ! test -f "$d.done"; do
    f5=$(cat /sys/devices/system/cpu/cpu5/cpufreq/scaling_max_freq 2>/dev/null || echo 2745600)
    f6=$(cat /sys/devices/system/cpu/cpu6/cpufreq/scaling_max_freq 2>/dev/null || echo 1497600)
    if [ "${f6:-1497600}" -lt "${f5:-2745600}" ]; then
        main_early=3f; main_busy=3f; work_mask=3f; render_vr=30; bg_mask=c0
    else
        main_early=c0; main_busy=fc; work_mask=fc; render_vr=60; bg_mask=03
    fi
    gpid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1; exit}')
    if [ -n "$gpid" ] && [ -d "/proc/$gpid/task" ]; then
        for aux in $(ps -A -o PID,NAME | awk '/(wineserver|StratosLight[.]exe|dockhost[.]exe|explorer[.]exe|winhandler[.]exe)$/ {print $1}'); do
            taskset -ap "$bg_mask" "$aux" >/dev/null 2>&1 || true
        done
        vr_on=0
        test -s home/xuser-4/.wine/drive_c/stratos-xr/vr/stratos_xr.log && vr_on=1
        ntasks=$(ls "/proc/$gpid/task" 2>/dev/null | wc -l)
        for tdir in /proc/$gpid/task/*; do
            tid=${tdir##*/}
            [ -e "$tdir/comm" ] || continue
            if [ "$tid" = "$gpid" ]; then
                want=$main_early
                [ "${ntasks:-1}" -gt 6 ] && want=$main_busy
            else
                comm=$(cat "$tdir/comm" 2>/dev/null || true)
                case "$comm" in
                    "ACE: Render"*)
                        if [ "$vr_on" = 1 ]; then want=$render_vr; else want=$bg_mask; fi ;;
                    "ACE: METhread"*|"AK::"*|"CodecLooper"*|"GLThread"*) want=$bg_mask ;;
                    *) want=$work_mask ;;
                esac
            fi
            taskset -p "$want" "$tid" >/dev/null 2>&1 || true
        done
        if [ "${ntasks:-1}" -gt 12 ]; then /system/bin/sleep 4; else /system/bin/sleep 0.5; fi
    else
        /system/bin/sleep 0.5
    fi
done
) </dev/null >/dev/null 2>&1 &"""
REPLAY = r"""
while IFS= read -r -d "" kv; do
    case "$kv" in
        GUEST_PROGRAM_LAUNCHER_COMMAND=*) continue ;;
        [A-Za-z_]*=*) export "$kv" ;;
        *) exit 1 ;;
    esac
done </proc/HOLDER/environ
test "$HODLL" = libwow64fex.dll
test "$WINEPREFIX" = "$PWD/home/xuser/.wine"
case "$LD_PRELOAD" in *libmap_merge_shim.so*libstratos_turnip_ahb.so*) ;; *) exit 1;; esac
export STRATOS_ADB_RUN=SESSION
INIT_MASK
exec "${PWD%/*}/contents/Proton/11.0-2-arm64ec-7/bin/wine" explorer /desktop=shell,1280x720 winhandler.exe /dir TARGET
"""


def launch(p, entry, desktop, start, apply_env, *, sample=False, mode="all"):
    if mode not in ("all", "prime", "turbo") or (sample and mode == "turbo"):
        raise ValueError("Unsupported ADB core scheduling mode")
    if p.id != 4 or "screenSize=1280x720" not in desktop.splitlines():
        raise ValueError("Expected the fixed xuser-4 Direct profile")
    folder, exe = (r"C:\\stratos-xr\\vr\\direct", "hello_xr.exe") if sample else (r"C:\\stratos-xr", "StratosLight.exe")
    expected = "Exec=wine " + (folder + r"\\" + exe).replace("\\", "\\\\")
    if [line for line in desktop.splitlines() if line.startswith("Exec=")] != [expected]:
        raise ValueError("Unexpected Direct executable")
    token = secrets.token_hex(8)
    path = f"home/xuser-4/prime-{token}"
    overrides = {"GUEST_PROGRAM_LAUNCHER_COMMAND": f"/system/bin/sh;{path}.sh", "HODLL": "libwow64fex.dll"}
    modified = apply_env(desktop, overrides, overrides)
    p.put(f"files/imagefs/{path}.sh", HOLD.replace("SESSION", token).encode())
    p.put(entry, modified.encode())
    try:
        start()
        for _ in range(80):
            pid = p.private(f"cat files/imagefs/{path}.pid 2>/dev/null || true")
            if pid.isdecimal():
                break
            time.sleep(.25)
        else:
            raise ValueError("The Direct host did not start the debug helper")
    finally:
        if p.private("cat " + entry) != modified.strip():
            raise ValueError("Shortcut changed while starting the debug host")
        p.put(entry, desktop.encode())
    argv = [folder, f'"{exe}"'] + (["-g", "D3D12"] if sample else [])
    init_mask = "taskset -p 3f $$ >/dev/null" if mode == "turbo" else ":"
    replay = REPLAY.replace("INIT_MASK", init_mask).replace("TARGET", shlex.join(argv))
    turbo_bg = TURBO if mode == "turbo" else ":"
    cmd = (LAUNCH.replace("TURBO_BG", turbo_bg)
           .replace("'REPLAY'", shlex.quote(replay))
           .replace("SESSION", token)
           .replace("HOLDER", pid))
    print("ADB debug Wine session. Keep the device connected until normal exit.", flush=True)
    process = subprocess.Popen(p.adb + ["shell", "-T", p.as_app(cmd)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return process, token, sample


def pin_main(p, read_identity):
    ident = read_identity(p.adb)
    # Wine can reset affinity during startup. Only touch the verified main TID
    # after swapchain creation, once most workers already have their own masks.
    p.private(f"""
pid={ident.pid}
test "$(sed 's/^.*) //' /proc/$pid/stat | awk '{{print $20}}')" = {ident.start_ticks}
test "$(cat /proc/$pid/cpuset)" = /
taskset -p c0 "$pid"
grep -Eq '^Cpus_allowed_list:[[:space:]]+6-7$' /proc/$pid/status
""")
    if read_identity(p.adb) != ident:
        raise ValueError("Game changed during affinity request")
    print("Verified game main thread affinity 6-7. Check residency with boot-cores.sql.")


def finish(p, session):
    child, token, sample = session
    status = child.wait()
    # The APK cannot reap the debugger's WinHandler. Scope cleanup to our
    # own disposable helper and only after the guest and Steam sync finish.
    guard = "" if sample else 'grep -q "shutdown-complete=1" files/imagefs/home/xuser-4/.wine/drive_c/stratos-xr/steam.txt'
    p.private(r"""
d=files/imagefs/home/xuser-4/prime-SESSION_ID
if test -f "$d.done"; then
    rm -f "$d.sh" "$d.pid" "$d.ready"
fi
for i in $(seq 1 15); do
    if ! pidof wineserver >/dev/null; then rm -f "$d.done"; exit 0; fi
    if ! ps -A -o NAME | grep -Ei '(FlightSimulator2024|dockhost|StratosLight|hello_xr|explorer)[.]exe$' >/dev/null; then
        GUARD
        for pid in $(pidof winhandler.exe); do
            test "$(cat /proc/$pid/comm)" = winhandler.exe || continue
            tr '\000' '\n' </proc/$pid/environ | grep -Fxq 'STRATOS_ADB_RUN=SESSION_ID' || continue
            kill -KILL "$pid"
        done
    fi
    sleep 1
done
! pidof wineserver >/dev/null || exit 1
""".replace("GUARD", guard or ":").replace("SESSION_ID", token))
    # Sample callers arrive only after verified() checked the D3D12 report,
    # host draws, releases and xrDestroyInstance. Wine explorer on B3110
    # returns 1 even in this case. Preserve the diagnostic separately.
    if sample and status == 1:
        print("Warning: Wine launcher returned 1 after verified XR sample. Wine is idle.")
    elif status:
        raise SystemExit(f"Wine launcher returned {status}. Check guest shutdown evidence before accepting this run.")
