#!/usr/bin/env python3
"""Start MSFS through Valve's Windows client in the PICO prefix, without CEF."""
import argparse
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

if __package__:
    from .turnip import add_driver_options, select_v41
    from .phase1 import ACTIVE_DISPLAY, APP, APPID, CONFIG, EXE, IMMERSIVE, ROOT, WINDOW, Pico, require, settings, shortcut
else:
    from turnip import add_driver_options, select_v41
    from phase1 import ACTIVE_DISPLAY, APP, APPID, CONFIG, EXE, IMMERSIVE, ROOT, WINDOW, Pico, require, settings, shortcut

BUILD = ROOT / "build/steam"
STEAM = "Program Files (x86)/Steam"
CLIENT = ("SDL3.dll video64.dll steamclient64.dll tier0_s64.dll vstdlib_s64.dll crashhandler64.dll "
          "steamclient.dll tier0_s.dll vstdlib_s.dll crashhandler.dll steam.signatures "
          "bin/SteamService.dll bin/SteamService.exe bin/service_current_versions.vdf "
          "bin/service_minimum_versions.vdf resource/sourceinit.dat steamwebrtc64.dll").split()


def profile(container_id, login, debug_session=False, *, vr_test=False, spirv_cache=False, fex_cache=False,
            tso_relaxed=False, fex_oryon_10x=False, jsc_baseline=False, vfs_cache=False,
            boot_video_freeze=False, fex_private_exec=False):
    # Steam sets the game's AppID when it launches the owned entry.
    extra = dict(MADEIRA_STEAM_HOST_PROBE="1", MADEIRA_STEAM_HOST_SESSION="1",
                 MADEIRA_STEAM_HOST_LOG=r"C:\stratos-xr\steam.txt")
    require(not (vr_test and debug_session), "Use standard diagnostics in the VR test container")
    require(not spirv_cache or (vr_test and login), "SPIR-V cache requires a VR test launch")
    require(not fex_cache or (login and not vr_test), "FEX cache requires a windowed game launch")
    require(not jsc_baseline or (fex_oryon_10x or fex_private_exec),
            "--jsc-baseline requires --fex-oryon-10x or --fex-private-exec")
    require(not any((tso_relaxed, fex_oryon_10x, jsc_baseline, vfs_cache, boot_video_freeze)) or login,
            "10x optimization flags require a game launch")
    host = "StratosLight.exe" if vr_test else ("StratosNetHost.exe" if login and debug_session else "dockhost.exe")
    if login:
        extra.update(MADEIRA_STEAM_HOST_LOGIN="1", MADEIRA_STEAM_HOST_APPID=APPID,
                     MADEIRA_STEAM_HOST_LAUNCH="1", MADEIRA_STEAM_HOST_ARGUMENTS="-FastLaunch",
                     FEX_TSOENABLED="0" if tso_relaxed else "1",
                     FEX_VECTORTSOENABLED="0" if tso_relaxed else "1",
                     FEX_MEMCPYSETTSOENABLED="0" if tso_relaxed else "1",
                     FEX_HALFBARRIERTSOENABLED="0", FEX_DISKCACHE="0", FEX_MAXINST="500", FEX_MULTIBLOCK="1",
                     # Coherent GT runs its own x64 JavaScript engine inside FEX.
                     JSC_useLLInt="true", JSC_useJIT="true" if jsc_baseline else "false",
                     JSC_useRegExpJIT="false",
                     JSC_useConcurrentJIT="false", JSC_useConcurrentGC="false",
                     MADEIRA_DOCK_OFFLINE_LOGON="0",
                     MADEIRA_DOCK_AUTH_FILE=r"C:\stratos-xr\steam-session.bin",
                     # Winlator's default 12_1 would re-enable ROVs despite the disabled extension.
                     VKD3D_FEATURE_LEVEL="12_1",
                     VKD3D_DISABLE_EXTENSIONS="VK_EXT_fragment_shader_interlock",
                     # Keep the capability override local to the Steam game launch.
                     VKD3D_SHADER_MODEL="6_7", VKD3D_DEBUG="info",
                     VKD3D_LOG_FILE=r"C:\stratos-xr\msfs-vkd3d.log", DXVK_LOG_LEVEL="info",
                     DXVK_LOG_PATH=r"C:\stratos-xr")
        if tso_relaxed:
            extra["FEX_VOLATILEMETADATA"] = "1"
        if fex_oryon_10x or fex_private_exec:
            extra["STRATOS_FEX_PROFILE_STATS"] = "1"
            extra["STRATOS_FEX_EXEC_PAGES"] = "1"
        if jsc_baseline:
            extra["JSC_useDFGJIT"] = "false"
            extra["JSC_useFTLJIT"] = "false"
        if vfs_cache:
            extra["STRATOS_VFS_CACHE"] = "1"
        if boot_video_freeze:
            extra["STRATOS_BOOT_VIDEO_FREEZE"] = "1"
    if spirv_cache:
        extra.update(settings(CONFIG / "vr-spirv.env"))
    if fex_cache:
        # An environment-wide switch would override the per-executable rules.
        del extra["FEX_DISKCACHE"]
        extra["FEX_APP_CONFIG"] = "C:/stratos-xr/fex-window.json"
    if debug_session:
        extra.update(WINEDEBUG="-all,err+module,err+seh,err+mf,err+mfplat,err+ole,err+dxgi,err+vulkan,"
                               "err+winhttp,err+schannel,err+secur32,err+mshtml,trace+stratoshttp,trace+loaddll")
    return shortcut(container_id, False, diagnostics=not login or debug_session,
                    host=host, extra_env=extra, immersive=vr_test)


def install(p):
    steam = shlex.quote(f"{p.drive}/{STEAM}")
    if getattr(p, "vr_test", False):
        p.private(f"test -s {p.base}/MSFS2024/{EXE} && grep -qx result=pass {p.base}/sm67.txt && "
                  f"grep -qx quadVote=pass {p.base}/sm67.txt && test -f {p.base}/vr/.verified")
    else:
        p.private(f"test -s {p.base}/MSFS2024/{EXE} && grep -qx result=pass {p.base}/probe.txt")
    p.private(f"test ! -L {p.base}/vkd3d-cache && mkdir -p {p.base}/vkd3d-cache")
    for name in CLIENT:
        require((BUILD / "client" / name).is_file(), "Run scripts/build-steam.sh first")
    target = f"{steam}/.stratos-1769731672"
    installed = p.private(f"if test -f {target}; then echo installed; fi")
    if not installed:
        # The final rename never merges data into a pre-existing Steam tree.
        p.private(f"test ! -e {steam} && test ! -L {steam} && mkdir -p {p.base}/client.partial")
        with subprocess.Popen(["tar", "-cf", "-", *CLIENT], cwd=BUILD / "client", stdout=subprocess.PIPE) as src:
            with src.stdout:
                command = p.as_app(f"umask 077; cd {p.base}/client.partial; tar -xomf -")
                subprocess.run(p.adb + ["shell", "-T", command], stdin=src.stdout, check=True)
            require(src.wait() == 0, "Client transfer failed")
        p.private(f"touch {p.base}/client.partial/.stratos-1769731672 && "
                  f"test ! -e {steam} && mv -T {p.base}/client.partial {steam}")
    if getattr(p, "vr_test", False):
        p.put(f"{p.base}/StratosLight.exe", (ROOT / "build/StratosLight.exe").read_bytes())
    for name in ("dockhost.exe", "dock-notices.txt"):
        p.put(f"{p.base}/{name}", (BUILD / name).read_bytes())
    print("Valve client 1769731672 and Madeira Dock ready.", flush=True)


def start_probe(p):
    entry = f"{p.desktop}/StratosSteamProbe.desktop"
    p.put(entry, profile(p.id, False, vr_test=getattr(p, "vr_test", False)))
    p.private(f": > {p.base}/steam.txt; : > {p.base}/steam-probed")
    appdir = p.private("pwd")
    component = IMMERSIVE if getattr(p, "vr_test", False) else WINDOW
    print(p.shell(shlex.join(["am", "start", "-W", "-n", component,
                              "--ei", "container_id", str(p.id), "--es", "shortcut_path",
                              f"{appdir}/{entry}", "--es", "shortcut_name", "StratosSteamProbe"])))
    previous = ""
    for _ in range(90):
        report = p.private(f"cat {p.base}/steam.txt")
        if report != previous:
            print(report.removeprefix(previous).strip(), flush=True)
            previous = report
        if "probe-result=" in report:
            require("session-private-abi-verified=1" in report and "session-login-disabled=1" in report
                    and "probe-result=0" in report, "Headless client probe failed")
            p.put(f"{p.base}/steam-probed", b"1769731672\n")
            return
        time.sleep(1)
    raise ValueError("Headless client probe timed out")


def check_build(raw, stamp):
    values = dict(re.findall(r'^\s*"([A-Za-z]+)"\s+"([^"]*)"', raw, re.M))
    app, build, size, _ = stamp.split()
    require(app == APPID == values.get("appid") and values.get("StateFlags") == "4"
            and values.get("installdir") == "MSFS2024" and values.get("buildid") == build
            and values.get("SizeOnDisk") == size and build.isdecimal() and size.isdecimal(),
            "The installed build must match the staged game")
    return values


def game_manifest(steamapps, stamp):
    # Keep only the installed depot and public game metadata. Omit LastOwner,
    # LauncherPath and the user's host-specific settings.
    raw = (steamapps / f"appmanifest_{APPID}.acf").read_text()
    values = check_build(raw, stamp)
    build, size = values["buildid"], values["SizeOnDisk"]
    depot = re.search(r'"InstalledDepots"\s*\{\s*"2537591"\s*\{\s*"manifest"\s*"(\d+)"'
                      r'\s*"size"\s*"(\d+)"\s*\}\s*\}', raw)
    require(depot and depot[2] == size, "Unexpected MSFS depot layout")
    language = values.get("language", "english")
    require(re.fullmatch("[a-z]+", language), "Unexpected Steam language")
    return f'''"AppState"
{{
    "appid" "{APPID}"
    "universe" "1"
    "name" "Microsoft Flight Simulator 2024"
    "StateFlags" "4"
    "installdir" "MSFS2024"
    "SizeOnDisk" "{size}"
    "buildid" "{build}"
    "InstalledDepots"
    {{
        "2537591" {{ "manifest" "{depot[1]}" "size" "{size}" }}
    }}
    "InstallScripts" {{ "2537591" "InstallUtils\\\\InstallScript.vdf" }}
    "SharedDepots" {{ "228989" "228980" }}
    "UserConfig" {{ "language" "{language}" }}
    "MountedConfig" {{ "language" "{language}" }}
}}
'''.encode()


def manifest_for_launch(p, steamapps, manifest):
    # Desktop Steam can update independently of an already provisioned headset.
    # Read only public build fields from the device, leaving Steam's file intact.
    stamp = p.private(f"cat {p.base}/MSFS2024.build")
    fields = '^[[:space:]]*"(appid|StateFlags|installdir|SizeOnDisk|buildid)"[[:space:]]+'
    current = p.private(f"if test -e {manifest}; then echo present; "
                        f"grep -E '{fields}' {manifest} || true; fi")
    if current:
        check_build(current, stamp)
        return None
    return game_manifest(steamapps, stamp)


def stage_fex_cache(p):
    p.private(f"cd {p.base} && test ! -L fex-msfs && test ! -L fex-window.json && "
              "test ! -L fex-window.json.tmp && mkdir -p fex-msfs")
    p.put(f"{p.base}/fex-window.json", (CONFIG / "fex-window.json").read_bytes())


def prepare_game(p, steamapps, debug_session=False, turnip_v41=None, *, spirv_cache=False, fex_cache=False,
                 tso_relaxed=False, fex_oryon_10x=False, jsc_baseline=False, vfs_cache=False, boot_video_freeze=False,
                 write_shortcut=True):
    if fex_oryon_10x:
        if __package__:
            from . import window_fex
        else:
            import window_fex
        expected = window_fex.sha(window_fex.lifetime_binary("oryon-10x"))
        target = p.drive + "/windows/system32/libarm64ecfex.dll"
        stats = p.base + "/window-profile-stats-v1.bin"
        p.private(f'test ! -L {target} && test "$(sha256sum {target} | cut -c1-64)" = {expected} '
                  f'&& test ! -e {stats} && test ! -L {stats} || exit 1')
    apps = shlex.quote(f"{p.drive}/{STEAM}/steamapps")
    manifest = f"{apps}/appmanifest_{APPID}.acf"
    data = manifest_for_launch(p, steamapps, manifest)
    # Only a library alias is created. Keep the original game and probe paths.
    p.private(f"mkdir -p {apps}/common && cd {apps}/common && "
              "if [ ! -e MSFS2024 ]; then ln -s ../../../../stratos-xr/MSFS2024 MSFS2024; fi; "
              "test \"$(readlink MSFS2024)\" = ../../../../stratos-xr/MSFS2024 && "
              f"test -s MSFS2024/{EXE}")
    if data is not None:
        p.put(manifest, data)
    if not getattr(p, "vr_test", False):
        p.put(f"{p.home}/.fex-emu/AppConfig/{EXE}.json", (CONFIG / "fex-oryon-gen3.json").read_bytes())
    desktop = profile(p.id, True, debug_session, vr_test=getattr(p, "vr_test", False),
                      spirv_cache=spirv_cache, fex_cache=fex_cache,
                      tso_relaxed=tso_relaxed, fex_oryon_10x=fex_oryon_10x,
                      jsc_baseline=jsc_baseline, vfs_cache=vfs_cache,
                      boot_video_freeze=boot_video_freeze)
    if fex_cache:
        stage_fex_cache(p)
    if spirv_cache:
        p.private(f"test ! -L {p.base}/vkd3d-spirv && mkdir -p {p.base}/vkd3d-spirv")
    if debug_session:
        p.put(f"{p.base}/StratosNetHost.exe", (ROOT / "build/StratosNetHost.exe").read_bytes())
        p.private(f": > {p.base}/connectivity.txt")
    if turnip_v41:
        desktop = select_v41(p, desktop, turnip_v41)
    if write_shortcut:
        p.put(f"{p.desktop}/StratosSteam.desktop", desktop)
    return desktop


def prepare_redist(p, steamapps):
    # MSFS uses shared depot 228989 only. Steam still performs its normal
    # readiness and first-run checks when LaunchApp is requested.
    apps = shlex.quote(f"{p.drive}/{STEAM}/steamapps")
    manifest = f"{apps}/appmanifest_228980.acf"
    if p.private(f"if test -e {manifest}; then echo present; fi"):
        return
    raw = (steamapps / "appmanifest_228980.acf").read_text()
    values = dict(re.findall(r'^\s*"([A-Za-z]+)"\s+"([^"]*)"', raw, re.M))
    depot = re.search(r'"228989"\s*\{\s*"manifest"\s*"(\d+)"\s*"size"\s*"(\d+)"\s*\}', raw)
    require(depot and values.get("appid") == "228980" and values.get("StateFlags") == "4"
            and values.get("installdir") == "Steamworks Shared" and values.get("buildid", "").isdecimal(),
            "Expected Steamworks Common Redistributables depot 228989")
    folder = "Steamworks Shared/_CommonRedist/vcredist/2022"
    source = steamapps / "common" / folder
    names = ("VC_redist.x64.exe", "VC_redist.x86.exe", "installscript.vdf",
             "Microsoft Visual C++ 2022 x64.cmd", "Microsoft Visual C++ 2022 x86.cmd")
    require(not source.is_symlink() and all((source / n).is_file() and not (source / n).is_symlink()
                                            for n in names)
            and sum((source / n).stat().st_size for n in names) == int(depot[2]), "Incomplete VC++ redist")
    target = f"{apps}/common/{shlex.quote(folder)}"
    p.private(f"mkdir -p {target}")
    for name in names:
        path = f"{target}/{shlex.quote(name)}"
        if not p.private(f"if test -e {path}; then echo present; fi"):
            p.put(path, (source / name).read_bytes())
        require(p.private(f"stat -c %s {path}") == str((source / name).stat().st_size), "Redist size mismatch")
    p.put(manifest, f'''"AppState"
{{
    "appid" "228980"
    "universe" "1"
    "name" "Steamworks Common Redistributables"
    "StateFlags" "4"
    "installdir" "Steamworks Shared"
    "SizeOnDisk" "{depot[2]}"
    "buildid" "{values['buildid']}"
    "InstalledDepots" {{ "228989" {{ "manifest" "{depot[1]}" "size" "{depot[2]}" }} }}
    "InstallScripts" {{ "228989" "_CommonRedist\\\\vcredist\\\\2022\\\\installscript.vdf" }}
}}
'''.encode())
    print("Staged Steamworks shared depot 228989 (VC++ 2022).", flush=True)


def request_session(p, action):
    require(action in ("resume", "fresh", "forget"), "Unknown Steam session action")
    p.put(f"files/stratos-request-{p.id}", (action + "\n").encode("ascii"))
    # A surviving singleTask MainActivity otherwise consumes a retry in onNewIntent.
    print(p.shell(shlex.join(["am", "start", "-W", "-f", "0x10008000", "-n", APP + "/.MainActivity",
                              "--ei", "container_id", str(p.id), "--ez", "stratosSteam", "true"])),
          flush=True)


def launch(p, steamapps, debug_session=False, turnip_v41=None, fresh_login=False, *,
           spirv_cache=False, fex_cache=False, tso_relaxed=False, fex_oryon_10x=False,
           jsc_baseline=False, vfs_cache=False, boot_video_freeze=False):
    require(p.private(f"cat {p.base}/steam-probed 2>/dev/null || true") == "1769731672",
            "Run steam.py probe first")
    prepare_game(p, steamapps, debug_session, turnip_v41, spirv_cache=spirv_cache, fex_cache=fex_cache,
                 tso_relaxed=tso_relaxed, fex_oryon_10x=fex_oryon_10x,
                 jsc_baseline=jsc_baseline, vfs_cache=vfs_cache,
                 boot_video_freeze=boot_video_freeze)
    prepare_redist(p, steamapps)
    p.private(f": > {p.base}/steam.txt")
    request_session(p, "fresh" if fresh_login else "resume")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("probe", "status", "launch", "forget"))
    parser.add_argument("--serial")
    parser.add_argument("--vr-test", action="store_true",
                        help="Use the verified VR test prefix and its separate Steam Guard session")
    parser.add_argument("--spirv-cache", action="store_true",
                        help="Test serialized SPIR-V instead of driver identifiers in a separate directory")
    parser.add_argument("--fex-cache", action="store_true",
                        help="Test persistent FEX 2610 translation caching for windowed MSFS only")
    parser.add_argument("--tso-relaxed", action="store_true",
                        help="Disable FEX TSO barriers and enable VolatileMetadata=1 (Oryon Gen3)")
    parser.add_argument("--fex-oryon-10x", action="store_true",
                        help="Enable STRATOS_FEX_EXEC_PAGES=1 for the oryon-10x FEX build")
    parser.add_argument("--jsc-baseline", action="store_true",
                        help="Enable Coherent GT JSC Baseline JIT (DFG/FTL off); requires --fex-oryon-10x")
    parser.add_argument("--vfs-cache", action="store_true",
                        help="Enable O(1) read-only package directory cache (STRATOS_VFS_CACHE=1)")
    parser.add_argument("--boot-video-freeze", action="store_true",
                        help="Freeze 4K loading video after frame #1 (STRATOS_BOOT_VIDEO_FREEZE=1)")
    add_driver_options(parser)
    parser.add_argument("--debug-session", action="store_true",
                        help="Enable Wine diagnostics and test HTTPS connectivity")
    parser.add_argument("--fresh-login", action="store_true", help="Request a new Steam Guard QR for this launch")
    parser.add_argument("--steamapps", type=Path, default=Path.home() / ".steam/steam/steamapps")
    args = parser.parse_args()
    if args.spirv_cache and (not args.vr_test or args.action != "launch"):
        parser.error("--spirv-cache requires launch --vr-test")
    if args.fex_cache and (args.vr_test or args.action != "launch"):
        parser.error("--fex-cache requires a windowed launch")
    if args.jsc_baseline and not args.fex_oryon_10x:
        parser.error("--jsc-baseline requires --fex-oryon-10x")
    if any((args.tso_relaxed, args.fex_oryon_10x, args.jsc_baseline, args.vfs_cache, args.boot_video_freeze)) and args.action != "launch":
        parser.error("10x optimization flags only apply to launch")
    p = Pico(args.serial or subprocess.check_output(["adb", "get-serialno"], text=True).strip(),
             vr_test=args.vr_test)
    if args.action == "status":
        print(p.private(f"cat {p.base}/steam.txt"))
        return
    require(not p.shell(ACTIVE_DISPLAY), "Close the current WinlatorXR session first")
    require(not p.private("if test -s cache/stratos-qr.png; then echo active; fi"),
            "A Steam sign-in is pending. Reopen scripts/steam-qr.py to view it.")
    if args.action == "forget":
        request_session(p, "forget")
        return
    install(p)
    if args.action == "launch":
        launch(p, args.steamapps, args.debug_session, args.turnip_v41, args.fresh_login,
               spirv_cache=args.spirv_cache, fex_cache=args.fex_cache,
               tso_relaxed=args.tso_relaxed, fex_oryon_10x=args.fex_oryon_10x,
               jsc_baseline=args.jsc_baseline, vfs_cache=args.vfs_cache,
               boot_video_freeze=args.boot_video_freeze)
    else:
        start_probe(p)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"steam: {exc}")
