#!/usr/bin/env python3
"""D3D12 OpenXR validation inside the already running isolated WinlatorXR test."""
import argparse
from pathlib import Path
import re
import shlex
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/xr"
HOME = r'''
set -eu
umask 077
image="$PWD/files/imagefs"
proton="$PWD/files/contents/Proton/11.0-2-arm64ec-7"
cd "$image/home"
test "$(readlink xuser)" = ./xuser-4
cd xuser-4
test -f .stratos-ui-test
test -s .wine/drive_c/stratos-xr/MSFS2024.build
vr=.wine/drive_c/stratos-xr/vr
log=.wine/stratos-drive-d/Winlator/oxrwxr/logs/openxr_wxr.log
'''
IDLE = r'''
if ps -A -o NAME | grep -Eiq '(hello_xr|Handshake)[.]exe$'; then exit 1; fi
if test -s "$log" && ! tail -4 "$log" | grep -q 'Instance Destroyed'; then
    echo "Active or incomplete XR log. Close VR normally first." >&2
    exit 1
fi
'''
WINE = r'''
pid=$(ps -A -o PID,NAME | awk '/StratosUI.*steam[.]exe$|stratos-xr.*dockhost[.]exe$|MSFS2024.*FlightSimulator2024[.]exe$/ {print $1;exit}')
test -n "$pid"
shim=$(grep -m1 libmap_merge_shim.so /proc/"$pid"/maps | sed -E 's/.* (\/data\/app\/.*libmap_merge_shim.so)$/\1/')
test -f "$shim"
wine_reg() {
    env LD_LIBRARY_PATH="$image/usr/lib:/system/lib64" \
        LD_PRELOAD="$image/usr/lib/libandroid-sysvshm.so:$image/usr/lib/libevshim.so:$shim" \
        HOME="$image/home/xuser" USER=xuser TMPDIR="$image/usr/tmp" WINEPREFIX="$image/home/xuser/.wine" \
        PREFIX="$image/usr" PATH="$proton/bin:$image/usr/bin:/system/bin" FONTCONFIG_PATH="$image/usr/etc/fonts" \
        WINEESYNC=1 WINEFSYNC=1 WINEDEBUG=-all HODLL=libwow64fex.dll \
        ANDROID_SYSVSHM_SERVER="$image/usr/tmp/.sysvshm/SM0" DISPLAY=:0 WINE_NO_DUPLICATE_EXPLORER=1 \
        PROTON_DISABLE_LSTEAMCLIENT=1 "$proton/bin/wine" reg.exe "$@"
}
key='HKLM\Software\Khronos\OpenXR\1'
orig='C:\openxr\wineopenxr64.json'
plain='C:\stratos-xr\vr\runtime.json'
meter='C:\stratos-xr\vr\meter.json'
runtime() { wine_reg query "$key" /v ActiveRuntime |tr -d '\r' |awk '/ActiveRuntime/ {print $NF}'; }
cur=$(runtime)
case "$cur" in
    "$orig"|"$plain"|"$meter") ;;
    *) echo 'Unrecognized active OpenXR runtime.' >&2; exit 1 ;;
esac
'''
MAP = r'''
(
cd .wine/dosdevices
case "$(readlink d:)" in
    /storage/emulated/0/Download)
        if ! test -e ../.stratos-previous-d; then readlink d: > ../.stratos-previous-d; fi
        test "$(cat ../.stratos-previous-d)" = /storage/emulated/0/Download
        mkdir -p ../stratos-drive-d/Winlator/oxrwxr/logs
        printf 'direct_transport=0\n' > ../stratos-drive-d/Winlator/oxrwxr/conf.txt
        ln -s ../stratos-drive-d .stratos-d-next
        mv -T .stratos-d-next d:
        ;;
    ../stratos-drive-d) test -s ../.stratos-previous-d ;;
    *) echo 'Unknown D: mapping.' >&2; exit 1 ;;
esac
)
'''
FILES = r'''
if ! test -d "$vr"; then mkdir "$vr"; touch "$vr/.stratos-test"; fi
test -f "$vr/.stratos-test"
if test -f "$vr/.verified"; then mv "$vr/.verified" "$vr/.verified.previous"; fi
test -s "$vr/../MSFS2024/openxr_loader.dll"
cp "$vr/../MSFS2024/openxr_loader.dll" "$vr/openxr_loader.dll"
'''
PREPARE = r'''
if ! test -f .stratos-xr-original; then
    test "$cur" = "$orig"
    printf '%s\n' "$cur" > .stratos-xr-original
fi
test "$(cat .stratos-xr-original)" = "$orig"
for lib in openxr_loader d3d11 dxgi d3d12 d3d12core d3dcompiler_47; do
    wine_reg add 'HKCU\Software\Wine\AppDefaults\hello_xr.exe\DllOverrides' /v "$lib" /t REG_SZ /d native,builtin /f >/dev/null
done
wine_reg add "$key" /v ActiveRuntime /t REG_SZ /d "$meter" /f >/dev/null
test "$(runtime)" = "$meter"
'''
RESTORE = r'''
test "$(cat .stratos-xr-original)" = "$orig"
test "$(cat .wine/.stratos-previous-d)" = /storage/emulated/0/Download
wine_reg add "$key" /v ActiveRuntime /t REG_SZ /d "$orig" /f >/dev/null
test "$(runtime)" = "$orig"
cd .wine/dosdevices
if test "$(readlink d:)" = ../stratos-drive-d; then
    ln -s /storage/emulated/0/Download .stratos-d-next
    mv -T .stratos-d-next d:
fi
test "$(readlink d:)" = /storage/emulated/0/Download
'''
PROBES = {"hello": ("hello_xr.exe", b"-g D3D12", "hello.txt"),
          "handshake": ("Handshake.exe", b"", "packet.txt")}


def device(command, data=None):
    return subprocess.check_output(["adb", "shell", "-T", shlex.join(
        ["run-as", "com.winlator.cmod", "sh", "-ec", HOME + command])],
        input=data, timeout=60).decode(errors="replace").replace("\r", "")


def packet(action):
    # Exactly the two fixed probes via WinlatorXR's local WinHandler.exec protocol.
    exe, args, _ = PROBES[action]
    name = ("C:\\stratos-xr\\vr\\" + exe).encode("ascii")
    msg = struct.pack("<BIII", 2, len(name) + len(args) + 8, len(name), len(args)) + name + args
    if len(msg) > 64:
        raise ValueError("Probe command too long")
    return msg


def verify(report):
    samples = re.findall(r'XR submit frames=(\d+) views=2 fps=(\d+\.\d+)', report)
    return bool(samples and int(samples[-1][0]) >= 150 and float(samples[-1][1]) > 0
                and "ending test" in report and "xrDestroyInstance: SUCCESS" in report
                and "blitD3D12ToPreview: Copied" in report
                and re.search(r'^total=[1-9]\d* n=[1-9]\d* ms=[\d.]+ fps=[1-9]', report, re.M))


def summary(report):
    """Combine nonoverlapping intervals. Do not average window FPS or percentiles."""
    count = previous = slow = measured = 0
    elapsed = submission = 0.0
    for line in report.splitlines():
        if not line.startswith("total="):
            continue
        row = re.fullmatch(r'total=(\d+) n=(\d+) ms=(\d+\.\d+) (.*) over36=(\d+)', line)
        if not row:
            raise ValueError("Incomplete frame window")
        total, n, ms, fields, over = row.groups()
        total, n, over, ms = int(total), int(n), int(over), float(ms)
        if not 0 < n <= 1024 or not 0 <= over <= n or ms <= 0 or total < n:
            raise ValueError("Invalid frame window")
        if previous and total - previous != n:
            raise ValueError("Non-contiguous frame windows")
        previous = total
        count += n
        elapsed += ms
        slow += over
        end = re.search(r'\bendMean=(\d+\.\d+)\b', fields)
        if end:
            submission += n * float(end[1])
            measured += n
    if not count:
        return "Waiting for a full projection timing window"
    result = (f"{count} intervals in {elapsed / 1000:.2f} s, {1000 * count / elapsed:.2f} FPS, "
              f"{100 * slow / count:.1f}% over 27.78 ms, mean {elapsed / count:.2f} ms")
    if measured == count:
        result += f", xrEndFrame mean {submission / count:.2f} ms"
    return result


# A successfully ended session and a previous run may leave both files behind.
ACTIVE = r'''
active_game() {
    test -s "$log" && test -s "$vr/game.frames" || return 1
    ps -A -o NAME | grep -qi 'MSFS2024.*FlightSimulator2024[.]exe$' || return 1
    if ps -A -o NAME | grep -qi 'hello_xr[.]exe$'; then return 1; fi
    grep -q 'xrCreateSession: SUCCESS (D3D12' "$log" || return 1
    grep -E 'xrBeginSession called|xrDestroySession: SUCCESS|Instance Destroyed' "$log" |
        tail -1 | grep -q 'xrBeginSession called'
}
'''


def cache_type(header, size):
    """Decode only the VKS4 stream header and first entry header (vkd3d b5cecb26)."""
    if len(header) < 48 or size < len(header):
        return "incomplete header"
    if header[:4] != b"VKS\x04":
        return "unknown format"
    # The internal stream archive never sets USE_PIPELINE_CACHE_UUID. A
    # nonzero UUID therefore identifies this build's shader identifier mode.
    if any(header[32:48]):
        return "shader module identifiers"
    if len(header) < 72:
        return "no complete entry header"
    length, kind = struct.unpack_from("<II", header, 64)
    if not length or 72 + length > size:
        return "incomplete first entry"
    if kind == 0:
        return "SPIR-V entry present"
    return "no identifier UUID, SPIR-V unconfirmed"


def cache_status():
    # Read at most 72 bytes per archive. No shader bodies leave the device.
    rows = device(r'''
cd "$vr/.."
for dir in vkd3d-cache vkd3d-spirv; do
    test -d "$dir" && test ! -L "$dir" || continue
    for app in FlightSimulator2024 StratosSM67; do
        for suffix in cache cache.write; do
            f="$dir/vkd3d-proton.$app.exe.$suffix"
            test -f "$f" && test ! -L "$f" || continue
            size=$(stat -c %s "$f")
            printf '%s %s ' "$f" "$size"
            od -An -v -tu1 -N72 "$f" | tr '\n' ' '
            echo
        done
    done
done
''')
    if not rows:
        print("No pipeline archives yet")
    for line in rows.splitlines():
        path, count, *values = line.split()
        kind = cache_type(bytes(map(int, values)), int(count))
        print(f"{path}  {count} bytes  {kind}")


def prepare():
    files = {f: (OUT / f).read_bytes() for f in (
        "runtime.json", "meter.json", "meter.dll", "openxr_wxr.dll", "hello_xr.exe", "Handshake.exe")}
    device(IDLE + WINE + MAP + FILES)
    for name, blob in files.items():
        device(IDLE + 'test -f "$vr/.stratos-test"; cd "$vr"; '
               f'cat > {name}.tmp && mv {name}.tmp {name}', blob)
    device(IDLE + WINE + PREPARE)
    print("OpenXR meter enabled in the isolated test prefix.", flush=True)


def run(action):
    _, _, report = PROBES[action]
    device(IDLE + r'''
test -f "$vr/.stratos-test"
test "$(readlink .wine/dosdevices/d:)" = ../stratos-drive-d
if test -s "$log"; then mv "$log" "$log.$(date +%s)"; fi
cd "$vr"
for f in sample.frames ''' + report + r''' ; do
    if test -f "$f"; then mv "$f" "$f.previous"; fi
done
toybox nc -4 -u -q 1 -w 1 127.0.0.1 7946
''', packet(action))
    for _ in range(28):
        time.sleep(2)
        text = device(f'if test -s "$vr/{report}"; then tail -8 "$vr/{report}"; fi')
        if action == "handshake":
            if text.count("v7=1") >= 5:
                print("WinlatorXR v7 loopback 5/5")
                return
            continue
        if "ending test" in text:
            evidence = device(r'''
grep -E 'xrDestroyInstance: SUCCESS|blitD3D12ToPreview: Copied' "$log" | tail -2
if test -s "$vr/sample.frames"; then tail -2 "$vr/sample.frames"; fi
''')
            if verify(text + evidence):
                print(text + evidence)
                device(IDLE + 'mv "$log" "$log.sample"; touch "$vr/.verified"')
                return
    raise ValueError("No verified completion. Do not launch the game in VR.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "resume", "hello", "handshake", "status", "measure", "cache", "restore"])
    action = parser.parse_args().action
    if action == "prepare":
        prepare()
    elif action == "resume":
        device(IDLE + WINE + r'''
test -f "$vr/.stratos-test"
test -f "$vr/.verified"
test "$cur" = "$meter"
test -s "$vr/meter.dll"
test -s "$vr/openxr_wxr.dll"
''' + MAP)
        print("Verified OpenXR runtime and session D: mapping")
    elif action == "restore":
        device(IDLE + WINE + RESTORE)
        print("Restored active runtime and D: mapping")
    elif action == "cache":
        cache_status()
    elif action == "measure":
        report = device(ACTIVE + r'''
active_game || exit 1
age=$(($(date +%s) - $(stat -c %Y "$vr/game.frames")))
if test "$age" -gt 15; then
    echo "No fresh projection window for $age seconds" >&2
    exit 1
fi
tail -12 "$vr/game.frames"
''')
        print(summary(report))
    elif action == "status":
        print(device(ACTIVE + r'''
date; grep -E 'MemAvailable|SwapFree' /proc/meminfo
if test -s "$log"; then
    grep -E 'xrCreateSession: SUCCESS|xrBeginSession called|xrCreateSwapchain\(D3D12\)|xrDestroySession: SUCCESS' "$log" |tail -8
    grep -c 'blitD3D12ToPreview: Copied' "$log" || :
fi
if active_game; then
    ls -l "$vr/game.frames"
    tail -5 "$vr/game.frames"
else
    echo "No current MSFS frame report"
fi
'''))
    else:
        run(action)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if isinstance(exc, (ValueError, OSError)) else "Device check failed")
