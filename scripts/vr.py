#!/usr/bin/env python3
"""D3D12 OpenXR validation inside the already running isolated WinlatorXR test."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/xr"
STRATOS_XR_JSON = r"C:\stratos-xr\vr\stratos_xr.json"
SR_MODES = {"off": 0, "pico-sr": 1, "pico-sharpen": 2, "sgsr1": 3}
INTERP_MODES = {"ptw-depth": 0, "qcom-appsw": 1}
TRACK2_ARTIFACTS = {
    "d3d12core.dll": ROOT / "build/vkd3d-ahb/d3d12core.dll",
    "libstratos_turnip_ahb.so": ROOT / "build/turnip-ahb/libstratos_turnip_ahb.so",
    "stratos_xr.dll": ROOT / "build/xr-bridge/aarch64-windows/stratos_xr.dll",
    "stratos_xr.so": ROOT / "build/xr-bridge/aarch64-unix/stratos_xr.so",
    "stratos_xr.json": ROOT / "build/xr-bridge/stratos_xr.json",
}
TRACK2_PINNED_SHA256 = {
    "d3d12core.dll": "bc728ad94902b809441f4ef13d736b18e5189891dd77bb07618bf07a0e5c60c1",
    "libstratos_turnip_ahb.so": "2d30a59f84a2cbd719a7498853a8defc737fed57b2e5b568ebd876a84ebf81ed",
    "stratos_xr.dll": "f824e4b2c58f4c98ef3ffb3014e0cc3da6409e74f76230453d46819cad202434",
    "stratos_xr.so": "0998541be21c7924056be3b4e9d7892e9283bc281dc61ad902782d6496fdf3da",
    "stratos_xr.json": "28a5e31007b0e9e3c0f5bd01374124da08c82b52a929538176bd5810c1c9e3ae",
}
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
stratos_xr='C:\stratos-xr\vr\stratos_xr.json'
runtime() { wine_reg query "$key" /v ActiveRuntime |tr -d '\r' |awk '/ActiveRuntime/ {print $NF}'; }
cur=$(runtime)
case "$cur" in
    "$orig"|"$plain"|"$meter"|"$stratos_xr") ;;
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
for k in 'HKCU\Software\Wine\DllOverrides' 'HKCU\Software\Wine\AppDefaults\hello_xr.exe\DllOverrides'; do
    wine_reg delete "$k" /v stratos_xr /f >/dev/null 2>&1 || true
done
(
cd .wine/dosdevices
if test "$(readlink d:)" = ../stratos-drive-d; then
    ln -s /storage/emulated/0/Download .stratos-d-next
    mv -T .stratos-d-next d:
fi
test "$(readlink d:)" = /storage/emulated/0/Download
)
if test -f "$vr/d3d12core.stock"; then
    cp -p "$vr/d3d12core.stock" .wine/drive_c/windows/system32/d3d12core.dll
fi
# Remove only the builtin copies that prepare_track2 itself created.
if test -f "$vr/.stratos-xr-had-builtin-pe-proton"; then
    rm -f "$proton/lib/wine/aarch64-windows/stratos_xr.dll" "$vr/.stratos-xr-had-builtin-pe-proton"
fi
if test -f "$vr/.stratos-xr-had-builtin-pe-system32"; then
    rm -f .wine/drive_c/windows/system32/stratos_xr.dll "$vr/.stratos-xr-had-builtin-pe-system32"
fi
if test -f "$vr/.stratos-xr-had-builtin-unix-proton"; then
    rm -f "$proton/lib/wine/aarch64-unix/stratos_xr.so" "$vr/.stratos-xr-had-builtin-unix-proton"
fi
rm -f "$vr/.verified-stratos"
'''
PROBES = {"hello": ("hello_xr.exe", b"-g D3D12", "hello.txt"),
          "handshake": ("Handshake.exe", b"", "packet.txt"),
          "net": (r"direct\NetProbe.exe", b"", "connectivity.txt"),
          "html": (r"direct\HtmlProbe.exe", b"", "html-probe.txt"),
          "SCread": (r"direct\SCread.exe", b"", "SCread.txt"),
          "SCload": (r"direct\SCload.exe", b"", "SCload.txt"),
          "SCcockpit": (r"direct\SCcockpit.exe", b"", "SCcockpit.txt")}


def device(command, data=None):
    return subprocess.check_output(["adb", "shell", "-T", shlex.join(
        ["run-as", "com.winlator.cmod", "sh", "-ec", HOME + command])],
        input=data, timeout=60).decode(errors="replace").replace("\r", "")


def packet(action):
    # Only fixed probes via WinlatorXR's local WinHandler.exec protocol.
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


def verify_stratos(report, log):
    """Verify a hello_xr D3D12 run through the StratosXR runtime (no legacy openxr_wxr.log).

    The runtime appends 'StratosXR frames=N views=V ...' lines to C:\\stratos-xr\\vr\\stratos_xr.log.
    """
    frames = [int(n) for n in re.findall(r'StratosXR frames=(\d+)', log)]
    return bool(frames and max(frames) >= 150 and "ending test" in report
                and re.search(r'xrDestroyInstance[^\n]*(?:SUCCESS|success|ok)', report + log))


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


def verify_track2_artifacts(artifacts=None, expected_sha256=None):
    """Verify local Track 2 zero-copy bridge artifacts, binary headers, and pinned SHA-256s."""
    table = TRACK2_ARTIFACTS if artifacts is None else artifacts
    pinned = TRACK2_PINNED_SHA256 if (artifacts is None and expected_sha256 is None) else (expected_sha256 or {})
    digests = {}
    for name, path in table.items():
        if not path.is_file():
            raise ValueError(f"Missing Track 2 artifact {name}: {path}")
        data = path.read_bytes()
        if name.endswith(".dll"):
            if data[:2] != b"MZ":
                raise ValueError(f"{name} is not a PE image")
            if name == "stratos_xr.dll" and data[64:81] != b"Wine builtin DLL\0":
                raise ValueError("stratos_xr.dll missing Wine builtin DLL stamp at offset 64")
        elif name.endswith(".so"):
            if data[:4] != b"\x7fELF":
                raise ValueError(f"{name} is not an ELF shared object")
        elif name.endswith(".json"):
            parsed = json.loads(data.decode("utf-8"))
            if "runtime" not in parsed:
                raise ValueError(f"{name} missing OpenXR runtime block")
        digest = hashlib.sha256(data).hexdigest()
        if name in pinned and pinned[name] != digest:
            raise ValueError(f"{name} SHA-256 mismatch: expected {pinned[name]}, got {digest}")
        sha_file = path.parent / "sha256.txt"
        if sha_file.is_file():
            for line in sha_file.read_text().splitlines():
                parts = line.split()
                if len(parts) >= 2 and Path(parts[1]).name == name and parts[0] != digest:
                    raise ValueError(f"{name} SHA-256 mismatch against {sha_file}")
        digests[name] = digest
    return digests


def track2_env(sr_mode="sgsr1", interp_mode="ptw-depth", remote_ahb_so=None):
    """Build opt-in Track 2 environment overrides for StratosXR AHB zero-copy VR."""
    if sr_mode not in SR_MODES:
        raise ValueError(f"Unsupported sr_mode: {sr_mode}")
    if interp_mode not in INTERP_MODES:
        raise ValueError(f"Unsupported interp_mode: {interp_mode}")
    env = {
        "STRATOS_XR_AHB": "1",
        "STRATOS_XR_SR_MODE": str(SR_MODES[sr_mode]),
        "STRATOS_XR_INTERP_MODE": str(INTERP_MODES[interp_mode]),
        "XR_RUNTIME_JSON": STRATOS_XR_JSON,
    }
    if interp_mode == "qcom-appsw":
        env["STRATOS_XR_SPACEWARP"] = "1"
    if remote_ahb_so:
        env["LD_PRELOAD"] = remote_ahb_so
    return env


# Track 2 on-device staging. Wine only attaches stratos_xr.so (unixlib) when stratos_xr.dll is
# loaded as a *builtin* from system32 and both halves sit in lib/wine/aarch64-{windows,unix}.
TRACK2_BUILTINS = r'''
pe_p="$proton/lib/wine/aarch64-windows/stratos_xr.dll"
pe_s=.wine/drive_c/windows/system32/stratos_xr.dll
so_p="$proton/lib/wine/aarch64-unix/stratos_xr.so"
test -d "$proton/lib/wine/aarch64-windows" && test -d "$proton/lib/wine/aarch64-unix"
test ! -L "$pe_p" && test ! -L "$pe_s" && test ! -L "$so_p"
if ! test -e "$pe_p"; then touch "$vr/.stratos-xr-had-builtin-pe-proton"; fi
if ! test -e "$pe_s"; then touch "$vr/.stratos-xr-had-builtin-pe-system32"; fi
if ! test -e "$so_p"; then touch "$vr/.stratos-xr-had-builtin-unix-proton"; fi
cp "$vr/aarch64-windows/stratos_xr.dll" "$pe_p.tmp" && mv -f "$pe_p.tmp" "$pe_p"
cp "$vr/aarch64-windows/stratos_xr.dll" "$pe_s.tmp" && mv -f "$pe_s.tmp" "$pe_s"
cp "$vr/aarch64-unix/stratos_xr.so" "$so_p.tmp" && mv -f "$so_p.tmp" "$so_p"
cmp "$vr/aarch64-windows/stratos_xr.dll" "$pe_p"
cmp "$vr/aarch64-windows/stratos_xr.dll" "$pe_s"
cmp "$vr/aarch64-unix/stratos_xr.so" "$so_p"
'''
TRACK2_REGISTRY = r'''
if ! test -f .stratos-xr-original; then
    test "$cur" = "$orig"
    printf '%s\n' "$cur" > .stratos-xr-original
fi
test "$(cat .stratos-xr-original)" = "$orig"
wine_reg add 'HKCU\Software\Wine\DllOverrides' /v stratos_xr /t REG_SZ /d builtin /f >/dev/null
for lib in stratos_xr openxr_loader d3d11 dxgi d3d12 d3d12core d3dcompiler_47; do
    mode=native,builtin
    if test "$lib" = stratos_xr; then mode=builtin; fi
    wine_reg add 'HKCU\Software\Wine\AppDefaults\hello_xr.exe\DllOverrides' /v "$lib" /t REG_SZ /d "$mode" /f >/dev/null
done
wine_reg add "$key" /v ActiveRuntime /t REG_SZ /d "$stratos_xr" /f >/dev/null
test "$(runtime)" = "$stratos_xr"
'''


def prepare_track2(sr_mode="sgsr1", interp_mode="ptw-depth"):
    digests = verify_track2_artifacts()
    device(IDLE + WINE + MAP + FILES)
    # hello_xr.exe: stage the locally built probe when present, otherwise require the one on the device.
    local_hello = OUT / "hello_xr.exe"
    if local_hello.is_file():
        blob = local_hello.read_bytes()
        device(IDLE + 'test -f "$vr/.stratos-test"; cat > "$vr/hello_xr.exe.tmp" && mv -f "$vr/hello_xr.exe.tmp" "$vr/hello_xr.exe"', blob)
    device('test -s "$vr/hello_xr.exe"')
    device(IDLE + r'''
test -f "$vr/.stratos-test"
mkdir -p "$vr/aarch64-windows" "$vr/aarch64-unix"
if ! test -f "$vr/d3d12core.stock"; then
    cp -p .wine/drive_c/windows/system32/d3d12core.dll "$vr/d3d12core.stock"
fi
''')
    uploads = (
        ("d3d12core.dll", ".wine/drive_c/windows/system32/d3d12core.dll"),
        ("stratos_xr.dll", "$vr/aarch64-windows/stratos_xr.dll"),
        ("stratos_xr.so", "$vr/aarch64-unix/stratos_xr.so"),
        ("stratos_xr.json", "$vr/stratos_xr.json"),
        ("libstratos_turnip_ahb.so", "$vr/libstratos_turnip_ahb.so"),
    )
    for name, dest in uploads:
        blob = TRACK2_ARTIFACTS[name].read_bytes()
        expected = digests[name]
        device(IDLE + f'cat > "{dest}.tmp" && test "$(sha256sum "{dest}.tmp" | cut -c1-64)" = {expected} && mv -f "{dest}.tmp" "{dest}"', blob)
    device(IDLE + TRACK2_BUILTINS)
    device(IDLE + WINE + TRACK2_REGISTRY)
    ahb_so = device('echo "$image/home/xuser-4/$vr/libstratos_turnip_ahb.so"').strip()
    env = track2_env(sr_mode, interp_mode, ahb_so)
    print(json.dumps({"runtime": STRATOS_XR_JSON, "sr_mode": sr_mode, "interp_mode": interp_mode, "env": env, "digests": digests}, indent=2))


def prepare():
    files = {f: (OUT / f).read_bytes() for f in (
        "runtime.json", "meter.json", "meter.dll", "openxr_wxr.dll", "hello_xr.exe", "Handshake.exe")}
    device(IDLE + WINE + MAP + FILES)
    for name, blob in files.items():
        device(IDLE + 'test -f "$vr/.stratos-test"; cd "$vr"; '
               f'cat > {name}.tmp && mv {name}.tmp {name}', blob)
    device(IDLE + WINE + PREPARE)
    print("OpenXR meter enabled in the isolated test prefix.", flush=True)


def run_stratos_hello():
    """hello_xr -g D3D12 through the StratosXR runtime (prepare --stratos-ahb first)."""
    _, _, report = PROBES["hello"]
    device(IDLE + WINE + r'''
test -f "$vr/.stratos-test"
test "$cur" = "$stratos_xr"
test -s "$vr/aarch64-windows/stratos_xr.dll"
test -s "$vr/hello_xr.exe"
test "$(readlink .wine/dosdevices/d:)" = ../stratos-drive-d
cd "$vr"
for f in sample.frames stratos_xr.log ''' + report + r''' ; do
    if test -f "$f"; then mv "$f" "$f.previous"; fi
done
toybox nc -4 -u -q 1 -w 1 127.0.0.1 7946
''', packet("hello"))
    for _ in range(28):
        time.sleep(2)
        text = device(f'if test -s "$vr/{report}"; then tail -8 "$vr/{report}"; fi')
        if "ending test" in text:
            log = device('if test -s "$vr/stratos_xr.log"; then tail -16 "$vr/stratos_xr.log"; fi')
            if verify_stratos(text, log):
                print(text + log)
                device('touch "$vr/.verified-stratos"')
                return
    raise ValueError("No verified StratosXR completion. Do not launch the game in VR.")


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
    parser.add_argument("--stratos-ahb", action="store_true",
                        help="Prepare or inspect the Track 2 AHB zero-copy Quad-Views runtime profile")
    parser.add_argument("--sr-mode", choices=tuple(SR_MODES), default="sgsr1",
                        help="Track 2 super-resolution / sharpen mode (default: sgsr1)")
    parser.add_argument("--interp-mode", choices=tuple(INTERP_MODES), default="ptw-depth",
                        help="Track 2 frame interpolation mode (default: ptw-depth)")
    args = parser.parse_args()
    action = args.action
    if action == "prepare":
        if args.stratos_ahb:
            prepare_track2(sr_mode=args.sr_mode, interp_mode=args.interp_mode)
        else:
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
        print("Restored active runtime, D: mapping, d3d12core.dll and StratosXR builtin staging")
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
        if action == "hello" and args.stratos_ahb:
            run_stratos_hello()
        else:
            run(action)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if isinstance(exc, (ValueError, OSError)) else "Device check failed")
