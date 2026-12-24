"""Opt-in B3110 Direct scheduling experiment for the debuggable APK."""
from pathlib import Path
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
/system/bin/rm -f "$d.pid" "$d.ready" "$d.done" "$d.sh" "$d.scheduler"
"""

# Do not send guest environment values to the PC, the command line or logs.
# Read the APK's initial environment, preserving spaces and literal quotes.
LAUNCH = r"""
cd files/imagefs
d=home/xuser-4/prime-SESSION
test "$(cat "$d.pid")" = "HOLDER"
test "$(tr '\000' ' ' </proc/HOLDER/cmdline)" = "/system/bin/sh $d.sh "
trap '/system/bin/touch "$d.done"; /system/bin/rm -f "$d.scheduler"' EXIT
test "$(readlink -f home/xuser)" = "$PWD/home/xuser-4"
! pidof wineserver >/dev/null || exit 1
test "$(awk '/^Cpus_allowed_list:/ {print $2}' /proc/self/status)" = 0-7
/system/bin/touch "$d.ready"
SCHEDULER /system/bin/env -i /system/bin/sh -ec 'REPLAY' </dev/null >/dev/null 2>&1
"""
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
    if mode == "turbo":
        root = Path(__file__).resolve().parents[1]
        binary = root / "build/direct-cores/direct-cores"
        build = root / "scripts/build-direct-cores.sh"
        sources = (build, root / "tools/android/direct_cores.c")
        if not binary.is_file() or any(src.stat().st_mtime_ns > binary.stat().st_mtime_ns for src in sources):
            subprocess.run([build], check=True)
        p.put(f"files/imagefs/{path}.scheduler", binary.read_bytes())
        p.private(f"chmod 700 files/imagefs/{path}.scheduler")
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
    replay = REPLAY.replace("TARGET", shlex.join(argv))
    scheduler = '"$d.scheduler" SESSION' if mode == "turbo" else ""
    cmd = (LAUNCH.replace("SCHEDULER", scheduler)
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
    rm -f "$d.sh" "$d.pid" "$d.ready" "$d.scheduler"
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
