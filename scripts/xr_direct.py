#!/usr/bin/env python3
"""Validate the direct D3D12 sample before a lightweight Steam run in xuser-4."""
import argparse
import hashlib
import re
import shlex
from pathlib import Path
import subprocess
import time

if __package__:
    from . import phase1, steam, vr, window_fex, fex_profile_device
else:
    import phase1, steam, vr, window_fex, fex_profile_device


def environment(p):
    root = p.private("pwd") + "/files/imagefs"
    native = p.shell("pm path com.winlator.cmod").splitlines()[0].removeprefix("package:").rsplit("/", 1)[0] + "/lib/arm64"
    preload = [root + "/usr/lib/libandroid-sysvshm.so", root + "/usr/lib/libevshim.so",
               native + "/libmap_merge_shim.so", root + "/home/xuser-4/.wine/drive_c/stratos-xr/vr/libstratos_turnip_ahb.so"]
    for path in preload:
        p.private("test -s " + shlex.quote(path))
    env = vr.track2_env(remote_ahb_so=":".join(preload))
    env.update(WINEDLLOVERRIDES="stratos_xr=b;wineopenxr=;openxr_loader,dxgi,d3d12,d3d12core,d3dcompiler_47=n,b",
               VKD3D_DISABLE_EXTENSIONS="VK_EXT_fragment_shader_interlock",
               VKD3D_FEATURE_LEVEL="12_1", VKD3D_SHADER_MODEL="6_7",
               VKD3D_LOG_FILE=r"C:\stratos-xr\vr\direct-vkd3d.log",
               FEX_TSOENABLED="1", FEX_VECTORTSOENABLED="1", FEX_MEMCPYSETTSOENABLED="1")
    return env


def stage(p):
    digests = vr.verify_track2_artifacts()
    vr.device('''
test -f "$vr/.stratos-test"
mkdir -p "$vr/aarch64-windows" "$vr/aarch64-unix" "$vr/direct"
cp "$vr/../MSFS2024/openxr_loader.dll" "$vr/direct/openxr_loader.dll"
rm -f "$vr/direct/registry-ready"
for f in hello.txt loader.txt stratos_xr.log direct-vkd3d.log .verified-stratos; do
    if test -f "$vr/$f"; then mv "$vr/$f" "$vr/$f.$(date +%s)"; fi
done
''')
    for name, rel in [("stratos_xr.dll", "aarch64-windows/"), ("stratos_xr.so", "aarch64-unix/"),
                      ("stratos_xr.json", ""), ("libstratos_turnip_ahb.so", ""),
                      ("d3d12core.dll", "direct/"), ("hello_xr.exe", "direct/")]:
        path = vr.TRACK2_ARTIFACTS.get(name, vr.OUT / name)
        data = path.read_bytes()
        dest = f"{p.base}/vr/{rel}{name}"
        p.put(dest, data)
        if p.private("sha256sum " + dest).split()[0] != digests.get(name, hashlib.sha256(data).hexdigest()):
            raise ValueError("Staging failed for " + name)
    vr.device(r'''
owned() {
    test ! -L "$1"
    test ! -e "$1" || test -f "$vr/.stratos-xr-had-builtin-$2" || cmp "$1" "$3"
}
owned "$proton/lib/wine/aarch64-windows/stratos_xr.dll" pe-proton "$vr/aarch64-windows/stratos_xr.dll"
owned .wine/drive_c/windows/system32/stratos_xr.dll pe-system32 "$vr/aarch64-windows/stratos_xr.dll"
owned "$proton/lib/wine/aarch64-unix/stratos_xr.so" unix-proton "$vr/aarch64-unix/stratos_xr.so"
''' + vr.TRACK2_BUILTINS)


def start(p, name, desktop):
    entry = f"{p.desktop}/{name}.desktop"
    p.put(entry, desktop)
    print(p.shell(shlex.join(["am", "start", "-W", "-n", phase1.IMMERSIVE,
                              "--ei", "container_id", str(p.id), "--es", "shortcut_path",
                              p.private("pwd") + "/" + entry, "--es", "shortcut_name", name])), flush=True)


def verified(report, log, host, views):
    # Restrict evidence to the last connection in this freshly started host.
    if "v3 bridge connected" not in host or not vr.verify_stratos(report, log):
        return False
    current = host.rsplit("v3 bridge connected", 1)[1]
    return (f"views={views} fps=" in report and
            re.search(rf"StratosXR frames=\d+ views={views} released=[1-9]\d+", log) is not None and
            re.search(rf"v3 draw success: drawn=\d{{3,}} frame=\d+ views={views} .*acquire=1 release=1", current) is not None and
            re.search(rf"v3 xrEndFrame success: submitted=\d{{3,}} drawn=\d+ frame=\d+ projections={views // 2}", current) is not None)


def select_runtime():
    # The sample waits for this handshake before its first loader call.
    vr.device(vr.WINE.replace("StratosUI.*steam", "explorer") + r'''
previous="$vr/direct/previous"
if test "$cur" != "$stratos_xr"; then
    printf '%s\n' "$cur" > "$previous"
    wine_reg add "$key" /v ActiveRuntime /t REG_SZ /d "$stratos_xr" /f >/dev/null
fi
test -s "$previous"
test "$(runtime)" = "$stratos_xr"
touch "$vr/direct/registry-ready"
''')


def webview_environment(p, overrides):
    # Stage in a private search directory. Dock must load its native client first.
    client = "71b391fe9f3e2006cbc81a5c75eef3eb4186012deabfdb2c8b7e8d4850ecf640"
    out = vr.OUT / "webview"
    data = (out / "steamclient64.dll").read_bytes()
    if data[64:81] != b"Wine builtin DLL\0":
        raise ValueError("Missing Wine builtin signature")
    dest = p.base + "/vr/direct/client"
    vr.device(r'''
test -f "$vr/.stratos-test"
cd "$vr/direct"
test ! -L client
mkdir -p client
rm -f client/steamclient64.dll
src="../../../Program Files (x86)/Steam"
cp "$src/steamclient64.dll" ValveClient.tmp && mv -f ValveClient.tmp client/ValveClient.dll
cp "$src/tier0_s64.dll" "$src/vstdlib_s64.dll" client/
rm -f webview.cmd webview.ack
if test -s surface.log; then mv surface.log "surface.$(date +%s).log"; fi
''')
    if p.private(f"sha256sum {dest}/ValveClient.dll").split()[0] != client:
        raise ValueError("Unrecognized client build")
    p.put(dest + "/surface.pending", data)
    if p.private(f"sha256sum {dest}/surface.pending").split()[0] != hashlib.sha256(data).hexdigest():
        raise ValueError("WebView staging failed")
    vr.device('touch "$vr/direct/webview.enabled"')
    overrides["WINEDLLPATH"] = p.private("pwd") + "/" + dest


def verify_fex_profile(mode):
    # An Android PID is not the Win32 PID stored in the FEX counters.
    output = subprocess.check_output(["bash", str(vr.ROOT / "scripts/live-probe.sh"), "window"],
                                     text=True, timeout=25)
    match = re.search(r"^gamePid=([1-9][0-9]*) ", output, re.MULTILINE)
    if not match:
        raise ValueError("Cannot identify the current Wine game process")
    pid = int(match[1])
    _, counters = fex_profile_device.snapshot(["adb"], pid, mode)
    print(f"FEX {mode} verified for Wine PID {pid}, partial invalidations={counters['exec_pages']['partial']}")


def game(p, *, webview=False, fex_mode=None):
    if fex_mode:
        if fex_mode not in fex_profile_device.EXEC_MODES:
            raise ValueError("Unsupported FEX execution profile")
        window_fex.check_build(fex_mode)
        window_fex.require_new_profile()
    digests = vr.verify_track2_artifacts()
    vr.device(r'''
test -f "$vr/.verified-stratos" && test -s "$vr/direct/previous" || exit 1
test -f "$vr/.stratos-test"
test -s "$vr/direct/d3d12core.dll"
grep -F -A2 '[Software\\Khronos\\OpenXR\\1]' .wine/system.reg | grep -Fxq '"ActiveRuntime"="C:\\stratos-xr\\vr\\stratos_xr.json"'
lib=.wine/drive_c/windows/system32/d3d12core.dll
test ! -L "$lib"
if ! test -f "$vr/direct/d3d12core.before"; then cp -p "$lib" "$vr/direct/d3d12core.before"; fi
cmp "$lib" "$vr/direct/d3d12core.before" || cmp "$lib" "$vr/direct/d3d12core.dll"
desktop=.wine/drive_c/users/xuser/Desktop/StratosSteam.desktop
if ! test -f "$vr/direct/steam.before"; then cp -p "$desktop" "$vr/direct/steam.before"; fi
''')
    for name, dest in (("stratos_xr.dll", "windows/system32/stratos_xr.dll"),
                       ("libstratos_turnip_ahb.so", "stratos-xr/vr/libstratos_turnip_ahb.so"),
                       ("stratos_xr.json", "stratos-xr/vr/stratos_xr.json"),
                       ("d3d12core.dll", "stratos-xr/vr/direct/d3d12core.dll")):
        if p.private(f"sha256sum {p.drive}/{dest}").split()[0] != digests[name]:
            raise ValueError("Re-run the direct sample before launching MSFS")
    unix = vr.device('sha256sum "$proton/lib/wine/aarch64-unix/stratos_xr.so"').split()[0]
    if unix != digests["stratos_xr.so"]:
        raise ValueError("Unexpected StratosXR unixlib")
    apps = Path.home() / ".steam/steam/steamapps"
    steam.install(p)
    steam.prepare_redist(p, apps)
    steam.prepare_game(p, apps)
    entry = p.desktop + "/StratosSteam.desktop"
    desktop = p.private("cat " + entry)
    overrides = environment(p)
    keys = ("WINEDLLOVERRIDES", "LD_PRELOAD", "XR_RUNTIME_JSON", "STRATOS_XR_AHB",
            "STRATOS_XR_SR_MODE", "STRATOS_XR_INTERP_MODE")
    if fex_mode:
        # Keep the original TSO and JSC settings in both arms of the comparison.
        if "STRATOS_FEX_" in desktop or "FEX_PROFILESTATS=" in desktop:
            raise ValueError("Conflicting FEX profile")
        overrides.update(STRATOS_FEX_PROFILE_STATS="1", STRATOS_FEX_EXEC_PAGES="1")
        keys += ("STRATOS_FEX_PROFILE_STATS", "STRATOS_FEX_EXEC_PAGES")
    if webview:
        webview_environment(p, overrides)
        desktop = desktop.replace("stratosDiagnostics=0", "stratosDiagnostics=1")
        overrides["WINEDEBUG"] = "-all,err+module,err+mscoree"
        keys += ("WINEDEBUG", "WINEDLLPATH")
    else:
        vr.device('rm -f "$vr/direct/webview.enabled"')
    desktop += " " + " ".join(f"{k}={overrides[k]}" for k in keys) + "\n"
    p.put(entry, desktop.encode())
    vr.device('''
lib=.wine/drive_c/windows/system32/d3d12core.dll
cp "$vr/direct/d3d12core.dll" "$lib.next" && mv -f "$lib.next" "$lib"
if test -s "$vr/../steam.txt"; then mv "$vr/../steam.txt" "$vr/direct/steam.$(date +%s).txt"; fi
: > "$vr/../steam.txt"
if test -f "$vr/stratos_xr.log"; then mv "$vr/stratos_xr.log" "$vr/direct/sample.$(date +%s).log"; fi
''')
    steam.request_session(p, "resume")
    if webview:
        activate_webview()
    wait_game()
    if fex_mode:
        verify_fex_profile(fex_mode)


def activate_webview():
    # Dock must have opened the native client before Wine sees this builtin.
    # The game's unmodified Steam API loads the client later, after startup.
    for _ in range(150):
        state = vr.device(r'''
if grep -Eq 'shutdown-complete=1|probe-result=[1-9]' "$vr/../steam.txt"; then
    echo stopped
elif grep -q 'Steam_BLoggedOn=1' "$vr/../steam.txt"; then
    cd "$vr/direct/client"
    mv surface.pending steamclient64.dll
    echo active
fi
''').strip()
        if state == "active":
            print("WebView backend staged after native client startup.")
            return
        if state == "stopped":
            break
        time.sleep(0.25)
    raise SystemExit("Native client startup not confirmed")


def wait_game():
    # An Android activity may finish before Dock has even launched the title.
    for _ in range(90):
        state = vr.device(r'''
if ps -A -o NAME | grep -qi 'steamwebhelper[.]exe$'; then exit 1; fi
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}')
if grep -Eq 'shutdown-complete=1|probe-result=[1-9]' "$vr/../steam.txt"; then echo stopped; exit 0; fi
if test -n "$pid" && grep -q 'launch-game-running=1' "$vr/../steam.txt"; then
    grep -q libmap_merge_shim.so "/proc/$pid/maps"
    grep -q libstratos_turnip_ahb.so "/proc/$pid/maps"
    tr '\000' '\n' < "/proc/$pid/environ" | grep -Fxq 'DXVK_CONFIG=dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120'
    tr '\000' '\n' < "/proc/$pid/environ" | grep -Fxq 'STRATOS_XR_AHB=1'
    echo ready
fi
''')
        if state.strip() == "stopped":
            raise SystemExit("Steam client ended before MSFS startup")
        if state.strip() == "ready":
            vr.device(vr.MAP)
            print("MSFS process verified with both shims and UMA limits. XR session pending.")
            return
        time.sleep(1)
    raise SystemExit("Steam did not report a running MSFS process within 90 seconds")


def wait_swapchain(attempts=120):
    # Steam reports running before the title finishes its single-threaded startup.
    # Only trust the current PID's graphics log, even after a failed launch.
    boot = subprocess.check_output(["adb", "shell", "awk '/^btime / {print $2}' /proc/stat"], text=True, timeout=10).strip()
    if not boot.isdecimal():
        raise ValueError("Missing boot time")
    for _ in range(attempts):
        state = vr.device(f"boot={boot}\n" + r'''
pid=$(ps -A -o PID,NAME | awk '/MSFS2024.*FlightSimulator2024[.]exe$/ {print $1}')
if test -z "$pid"; then echo ended; exit 0; fi
start=$(sed 's/^.*) //' "/proc/$pid/stat" | awk -v boot="$boot" -v hz="$(getconf CLK_TCK)" '{printf "%.0f", boot + int($20/hz)}')
file="$vr/../msfs-vkd3d.log"
if test -s "$file" && test "$(stat -c %Y "$file")" -ge "$start" && grep -q 'Creating swapchain' "$file"; then
    echo graphics
fi
''').strip()
        if state == "graphics":
            print("Current MSFS launch reached D3D12 swapchain creation.")
            return
        if state == "ended":
            raise SystemExit("MSFS exited before creating a swapchain")
        time.sleep(1)
    raise SystemExit("No fresh MSFS swapchain. Defer Steam diagnostics.")


def network_probe():
    vr.device(r'''
test -f "$vr/.stratos-test"
ps -A -o NAME | grep -q 'stratos-xr.*dockhost[.]exe$'
f="$vr/../connectivity.txt"
if test -f "$f"; then mv "$f" "$vr/direct/net.$(date +%s).txt"; fi
cat > "$vr/direct/NetProbe.exe.tmp" && mv "$vr/direct/NetProbe.exe.tmp" "$vr/direct/NetProbe.exe"
''', (vr.OUT / "NetProbe.exe").read_bytes())
    vr.device("toybox nc -4 -u -q 1 -w 1 127.0.0.1 7946", vr.packet("net"))
    for _ in range(65):
        time.sleep(1)
        result = vr.device('cat "$vr/../connectivity.txt" 2>/dev/null || true')
        if "finished" in result:
            lines = re.findall(r"^host=(?:live|xbox|xsts) (?:http|winHttpError)=\d+$", result, re.M)
            print("\n".join(lines))
            if len(lines) != 3 or any("http=" not in line for line in lines):
                raise SystemExit("Incomplete HTTPS connectivity")
            return
    raise SystemExit("Network diagnostic timed out")


def html_probe(p):
    """Use an independent, unnumbered pipe. Never claim the game's AppID."""
    vr.device(r'''
test -f "$vr/.stratos-test"
ps -A -o NAME | grep -q 'stratos-xr.*dockhost[.]exe$'
if ps -A -o NAME | grep -qi 'steamwebhelper[.]exe$'; then exit 1; fi
cd "$vr/direct"
if test -f webview.enabled; then echo "Use --game for the native HTML probe" >&2; exit 1; fi
if test -f html-probe.txt; then mv html-probe.txt "html-probe.$(date +%s).txt"; fi
cat > HtmlProbe.exe.tmp && mv HtmlProbe.exe.tmp HtmlProbe.exe
''', (vr.OUT / "HtmlProbe.exe").read_bytes())
    since = p.shell("date '+%m-%d %H:%M:%S.000'")
    vr.device("toybox nc -4 -u -q 1 -w 1 127.0.0.1 7946", vr.packet("html"))
    fields = ("unnumbered", "shell_open_probe", "libraries", "client021", "pipe",
              "global_user", "html005", "html_init", "html_shutdown", "release_pipe")
    for _ in range(20):
        time.sleep(0.5)
        report = vr.device('cat "$vr/direct/html-probe.txt" 2>/dev/null || true')
        flags = dict(re.findall(r"^(\w+)=([01])$", report, re.M))
        if "release_pipe" in flags or flags.get("unnumbered") == "0":
            break
    print(" ".join(f"{k}={flags[k]}" for k in fields if k in flags))
    received = p.shell(f"logcat -d -T {shlex.quote(since)} -s StratosBrowser:V | grep -c 'probe received' || true")
    print("android_received=" + str(int(received.isdecimal() and int(received) > 0)))
    if not all(flags.get(k) == "1" for k in fields if k not in ("shell_open_probe", "html_init", "html_shutdown")):
        raise SystemExit("Incomplete Steam pipe diagnostic")
    if flags.get("html_init") != "1":
        raise SystemExit("ISteamHTMLSurface Init failed on the independent pipe")
    if flags.get("html_shutdown") != "1":
        raise SystemExit("HTML shutdown failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--game", action="store_true")
    mode.add_argument("--game-webview", action="store_true")
    mode.add_argument("--stereo", action="store_true")
    mode.add_argument("--html-probe", action="store_true")
    mode.add_argument("--network-probe", action="store_true")
    parser.add_argument("--fex-mode", choices=fex_profile_device.EXEC_MODES,
                        help="Require a preinstalled, verified FEX DLL and a fresh private profile")
    args = parser.parse_args()
    if args.fex_mode and not args.game_webview:
        parser.error("--fex-mode requires --game-webview")
    serial = subprocess.check_output(["adb", "get-serialno"], text=True).strip()
    if args.serial and args.serial != serial:
        raise ValueError("Set ANDROID_SERIAL to the target PICO device")
    p = phase1.Pico(serial, vr_test=True)
    if args.network_probe or args.html_probe:
        wait_swapchain(attempts=1)
    if args.network_probe:
        return network_probe()
    if args.html_probe:
        return html_probe(p)
    p.private("! pidof wineserver >/dev/null || exit 1")
    if p.shell(phase1.ACTIVE_DISPLAY):
        raise ValueError("Close the previous WinlatorXR display first")
    if args.game or args.game_webview:
        game(p, webview=args.game_webview, fex_mode=args.fex_mode)
        return
    stage(p)
    env = environment(p)
    env["STRATOS_XR_WAIT_REGISTRY"] = "1"
    if args.stereo:
        env["STRATOS_XR_STEREO_PROBE"] = "1"
    entry = phase1.shortcut(p.id, False, diagnostics=True, host=r"vr\direct\hello_xr.exe",
                            extra_env=env, immersive=True)
    entry = entry.replace(b"Name=vr\\direct\\hello_xr", b"Name=StratosDirect").replace(
        b"StartupWMClass=vr\\direct\\hello_xr.exe", b"StartupWMClass=hello_xr.exe").replace(
        b"[Extra Data]", b"[Extra Data]\nexecArgs=-g D3D12")
    start(p, "StratosDirect", entry)
    for _ in range(30):
        if vr.device('test ! -s "$vr/hello.txt" || echo launched').strip():
            break
        time.sleep(0.5)
    else:
        raise ValueError("Direct sample did not start")
    pid = p.shell("pidof com.winlator.cmod:vr_process")
    if not pid.isdecimal():
        raise ValueError("Expected one active XR host")
    select_runtime()
    for _ in range(65):
        time.sleep(1)
        report = vr.device('cat "$vr/hello.txt" 2>/dev/null || true')
        if "ending test" in report:
            log = vr.device('tail -16 "$vr/stratos_xr.log" 2>/dev/null || true')
            host = p.shell(f"logcat -d --pid={pid} -s WxrDirect:V")
            if verified(report, log, host, 2 if args.stereo else 4):
                if not args.stereo:
                    vr.device('touch "$vr/.verified-stratos"')
                print(report[-700:], log)
                return
    raise SystemExit("No verified direct session. Inspect hello.txt and logcat.")


if __name__ == "__main__":
    main()
