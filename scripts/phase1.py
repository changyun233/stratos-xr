#!/usr/bin/env python3
"""Provision the PICO debug build via run-as, without shared-storage permissions."""
import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

if __package__:
    from .turnip import add_driver_options, select_v41
else:
    from turnip import add_driver_options, select_v41

ROOT = Path(__file__).resolve().parents[1]
APP = "com.winlator.cmod"
WINDOW = APP + "/.XServerDisplayActivity"
IMMERSIVE = APP + "/com.winlator.xr.runtime.Pico"
# MainActivity can remain alive after the dashboard is opened. Check for a
# display task instead of treating the whole package as a running game.
ACTIVE_DISPLAY = (f"pidof {APP}:vr_process || dumpsys activity activities | "
                  f"grep -F 'mActivityComponent={WINDOW}' || true")
APPID = "2537590"
EXE = "FlightSimulator2024.exe"
PROTON = "Proton-11.0-2-arm64ec-7"
PROBE = "StratosProbe.exe"
LAUNCHER = "StratosLaunch.exe"
CONFIG = ROOT / "configs"
DXGI = CONFIG / "msfs2024-uma.dxvk.conf"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def settings(path):
    result = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, value = map(str.strip, line.split("=", 1))
        require(key not in result and value and not any(ch.isspace() for ch in key + value),
                f"Invalid or duplicate setting: {key}")
        result[key] = value
    return result


def shortcut(container_id, probe, diagnostics=False, *, host=None, extra_env=None, immersive=False):
    env = settings(CONFIG / "container-env.env")
    budget = settings(DXGI)
    require(budget.get("dxgi.maxDeviceMemory") == "4096" and budget.get("dxgi.maxSharedMemory") == "5120",
            "Unsafe DXGI budget")
    # Winlator parses envVars on spaces. Never pass the .env file through a shell.
    env["DXVK_CONFIG"] = ";".join(f"{key}={val}" for key, val in budget.items())
    if probe or diagnostics:
        logfile = "vkd3d.log" if probe else "msfs-vkd3d.log"
        env.update(DXVK_LOG_LEVEL="info", DXVK_LOG_PATH=r"C:\stratos-xr",
                   VKD3D_DEBUG="info", VKD3D_LOG_FILE="C:\\stratos-xr\\" + logfile,
                   WINEDEBUG="-all,err+module,err+mscoree")
    if not probe and not host:
        env["SteamAppId"] = APPID
    if extra_env:
        env.update(extra_env)
    require(not any(c.isspace() for key, val in env.items() for c in key + val),
            "Shortcut environment cannot contain spaces")
    exe = host or (PROBE if probe else (LAUNCHER if diagnostics else EXE))
    path = "C:\\stratos-xr\\" + ("MSFS2024\\" if exe == EXE else "") + exe
    escaped = path.replace("\\", "\\" * 4)  # Shortcut.java unescapes in three passes.
    return "\n".join([
        "[Desktop Entry]", "Type=Application", f"Name={Path(exe).stem}",
        f"Exec=wine {escaped}", f"StartupWMClass={exe}", "", "[Extra Data]",
        f"container_id={container_id}", "screenSize=1280x720", "mapMergeShim=1",
        f"stratosWindow={int(not immersive)}",
        "use_pt=0", "use_xr_fps=1", f"stratosDiagnostics={int(probe or diagnostics)}",
        "envVars=" + " ".join(f"{k}={v}" for k, v in env.items()), "",
    ]).encode()


def steam_source(steamapps):
    manifest = (steamapps / f"appmanifest_{APPID}.acf").read_text()
    fields = dict(re.findall(r'^\s*"([A-Za-z]+)"\s+"([^"]*)"', manifest, re.M))
    require(fields.get("appid") == APPID and fields.get("StateFlags") == "4",
            "Expected fully installed Steam app 2537590")
    require(fields.get("installdir") == "MSFS2024", "Unexpected Steam install directory")
    game = steamapps / "common" / fields["installdir"]
    require(not game.is_symlink() and all((game / key).is_file() for key in (EXE, "steam_api64.dll", "openxr_loader.dll")),
            "Missing Steam Win32 game files")
    files = []
    size = 0
    for path in sorted(game.rglob("*")):
        name = path.relative_to(game).as_posix()
        require(not path.is_symlink(), f"Refusing symlink: {name}")
        if path.is_dir() or name in {"ClockSkew.json", "vkd3d-proton.cache", "vkd3d-proton.cache.write"}:
            continue
        require(path.is_file() and path.name.lower() != "steamwebhelper.exe"
                and not any(c in name for c in "\r\n\\"), f"Unexpected file: {name}")
        files.append(name)
        size += path.stat().st_size
    require(size == int(fields["SizeOnDisk"]), "Game size differs from Steam manifest. Check updates or local files.")
    print(f'Steam {APPID} build {fields["buildid"]}: {len(files)} files, {size:,} bytes', flush=True)
    return game, files, size, int(fields["buildid"])


class Pico:
    def __init__(self, serial, *, vr_test=False):
        self.adb = ["adb", "-s", serial]
        info = self.shell("getprop ro.product.manufacturer; getprop ro.product.name; getprop ro.product.cpu.abi")
        require(info.lower().splitlines() in (["pico", "swan", "arm64-v8a"], ["pico", "b3110", "arm64-v8a"]),
                "Expected PICO Space Pro (swan/B3110), select with --serial")
        # A separately provisioned, temporary Steam UI comparison must never
        # receive the normal installation, credentials or runtime backups.
        self.vr_test = vr_test
        if vr_test:
            # Never fall back to another prefix for the optional post-login VR run.
            raw = self.private('cd files/imagefs/home/xuser-4 && test -f .stratos-ui-test && '
                               'test -f .wine/drive_c/stratos-xr/vr/.verified && cat .container')
            require(json.loads(raw).get("id") == 4, "Unexpected VR test container")
        else:
            raw = self.private('for f in files/imagefs/home/xuser-*/.container; do '
                               'if [ -f "$f" ] && [ ! -f "${f%/*}/.stratos-ui-test" ]; then '
                               'cat "$f"; echo; fi; done')
        matches = [c for c in map(json.loads, filter(None, raw.splitlines())) if c.get("wineVersion") == PROTON]
        require(len(matches) == 1, "Expected one initialized Proton 11 WXR container")
        c = matches[0]
        self.id = int(c["id"])
        self.home = f"files/imagefs/home/xuser-{self.id}"
        self.drive = self.home + "/.wine/drive_c"
        self.base = self.drive + "/stratos-xr"
        self.desktop = self.drive + "/users/xuser/Desktop"
        require(c.get("mapMergeShim") and c.get("dxwrapper") == "vkd3d"
                and "vkd3dVersion=arm64ec-3.0.1-0" in c["dxwrapperConfig"].split(",")
                and c["graphicsDriver"] == "wrapper-v2"
                and "version=adrenotools-Turnip_Gen8_V37" in c["graphicsDriverConfig"].split(";")
                and c["emulator"] == "FEXCore" and c["fexcoreVersion"] == "2609",
                "Container does not match StratosXR device profile")
        active = self.private(f'if test -s {self.home}/.stratos-arm64ec/active-2; then '
                              f'cat {self.home}/.stratos-arm64ec/active-2; fi')
        fex = "2609"
        if active and not active.startswith("ecbcd1c294a85721"):
            fex = "2610 (experimental)"
        print(f'Container {self.id}: {PROTON}, Turnip Gen8 V37, VKD3D ARM64EC 3.0.1, FEX {fex}, map_merge_shim', flush=True)

    def shell(self, command, data=None):
        return subprocess.check_output(self.adb + ["shell", "-T", command], input=data).decode().strip()

    @staticmethod
    def as_app(command):
        return shlex.join(["run-as", APP, "sh", "-ec", command])

    def private(self, command, data=None):
        return self.shell(self.as_app(command), data)

    def put(self, path, data):
        self.private(f"umask 077; cat > {path}.tmp && mv -f {path}.tmp {path}", data)

    def status(self):
        print(self.shell("grep -E 'MemTotal|MemAvailable' /proc/meminfo; df -h /data; "
                         "ps -A | grep -E 'FlightSimulator2024.exe|StratosLaunch.exe|com.winlator.cmod:vr_process' || true"))
        print(self.private(f"if [ -d {self.base} ]; then cd {self.base}; "
                           'for f in MSFS2024.build MSFS2024.progress probe.txt sm67.txt context.txt window.txt connectivity.txt; do '
                           'if [ -f "$f" ]; then echo "--- $f"; cat "$f"; echo; fi; done; fi'))
        # Asobo reports also contain identifiers. Show just the boot stage and frame
        # counters, with timestamps so an earlier crash isn't taken for a live error.
        reports = shlex.quote(self.drive + "/users/xuser/AppData/Roaming/Microsoft Flight Simulator 2024")
        print(self.private(f'if test -d {reports}; then cd {reports}; '
                           'for f in AsoboReport-RunningSession.txt AsoboReport-Crash.txt; do '
                           'if test -s "$f"; then ls -l "$f"; '
                           'grep -E "^(Where|BuildVersion|FrameCount|TimeSpentRunningMs|LastStates|ExitApp)=" "$f" '
                           '| cut -c1-144; fi; done; fi'))
        logs = self.shell("logcat -d -s StratosXR:I | tail -12").splitlines()
        start = max((i for i, line in enumerate(logs) if "advertised gaze=" in line), default=0)
        print("\n".join(logs[start:]))

    def wait_report(self, probe):
        # PICO may defer the activity switch, so am start's return code is
        # insufficient. Only a fresh report from the guest proves launch.
        filename = "probe.txt" if probe else "launch.txt"
        previous = ""
        for _ in range(90):
            report = self.private(f"cat {self.base}/{filename}")
            if report != previous:
                print(report.removeprefix(previous).strip(), flush=True)
                previous = report
            if probe:
                if "result=pass" in report.splitlines():
                    return
                require(not re.search(r"result=fail|=0x[89A-Fa-f]\w{7}", report), "D3D12 probe failed")
            elif "exitCode=" in report or "Error=" in report:
                require("exitCode=0x00000000" in report, "MSFS did not exit cleanly, see launch.txt")
                return
            time.sleep(1)
        if not probe and "guestPid=" in previous:
            print("No exit code yet. Use status to inspect the guest.")
            return
        raise ValueError(f"No completed guest report in {filename}")

    def launch(self, probe, diagnostics, turnip_v41=None):
        exe = PROBE if probe else EXE
        name = "StratosProbe" if probe else "StratosMSFS2024"
        entry = f"{self.desktop}/{name}.desktop"
        appconfig = self.home + "/.fex-emu/AppConfig"
        if self.shell(ACTIVE_DISPLAY):
            raise ValueError("A WinlatorXR session is already open. Close it before launching.")
        self.private(f"mkdir -p {self.base}/vkd3d-cache {self.desktop} {appconfig}")
        if probe:
            self.put(f"{self.base}/{PROBE}", (ROOT / "build" / PROBE).read_bytes())
            self.private(f": > {self.base}/probe.txt")
        else:
            self.private(f"cd {self.base} && test -s MSFS2024/{EXE} && test -s MSFS2024.build "
                         "&& grep -qx result=pass probe.txt")
            if diagnostics:
                self.put(f"{self.base}/{LAUNCHER}", (ROOT / "build" / LAUNCHER).read_bytes())
                self.private(f": > {self.base}/launch.txt")
        profile = shortcut(self.id, probe, diagnostics)
        self.put(f"{self.base}/{DXGI.name}", DXGI.read_bytes())
        self.put(f"{appconfig}/{exe}.json", (CONFIG / "fex-oryon-gen3.json").read_bytes())
        if turnip_v41:
            profile = select_v41(self, profile, turnip_v41)
        self.put(entry, profile)
        appdir = self.private("pwd")
        print(self.shell(shlex.join(["am", "start", "-W", "-n", WINDOW,
                                     "--ei", "container_id", str(self.id), "--es", "shortcut_path",
                                     f"{appdir}/{entry}", "--es", "shortcut_name", name])), flush=True)
        if probe or diagnostics:
            self.wait_report(probe)

    def send_batch(self, game, files):
        # Bound the ADB server's outstanding USB writes to one batch.
        with tempfile.TemporaryFile() as listing:
            listing.write(b"".join(f.encode() + b"\0" for f in files))
            listing.seek(0)
            with subprocess.Popen(["tar", "-cf", "-", "--no-recursion", "--null", "-T", "-"],
                                  cwd=game, stdin=listing, stdout=subprocess.PIPE) as tar:
                command = self.as_app(f"umask 077; cd {self.base}/MSFS2024.partial && tar -xomf -")
                try:
                    subprocess.run(self.adb + ["shell", "-T", command], stdin=tar.stdout, check=True)
                finally:
                    tar.stdout.close()
                require(tar.wait() == 0, "Host tar failed")

    def stage(self, steamapps):
        game, files, size, build = steam_source(steamapps)
        cd = f"cd {self.base} && "
        self.private(f"mkdir -p {self.base}")
        stamp = f"{APPID} {build} {size} {len(files)}"
        existing = self.private(cd + "if [ -f MSFS2024.build ]; then cat MSFS2024.build; fi")
        if not existing:
            self.private(cd + "test ! -e MSFS2024 && test ! -e MSFS2024.partial")
            self.put(f"{self.base}/MSFS2024.build", stamp.encode())
        else:
            require(existing == stamp, "Another Steam build is present. Refusing to overwrite.")
        if self.private(cd + "if [ -d MSFS2024 ]; then echo installed; fi"):
            print("Already staged, checking launch files.")
        else:
            self.private(cd + "mkdir -p MSFS2024.partial")
            offset = int(self.private(cd + "if [ -f MSFS2024.progress ]; then cat MSFS2024.progress; else echo 0; fi"))
            require(0 <= offset <= len(files), "Invalid transfer offset")
            sizes = [(game / name).stat().st_size for name in files]
            space = int(self.private("df -k .").splitlines()[-1].split()[3]) * 1024
            require(space >= sum(sizes[offset:]) + (2 << 30), "Insufficient free device storage")
            done = sum(sizes[:offset])
            batch = 0
            for end in range(offset + 1, len(files) + 1):
                done += sizes[end - 1]
                batch += sizes[end - 1]
                if end == len(files) or batch >= 128 << 20:
                    self.send_batch(game, files[offset:end])
                    self.put(f"{self.base}/MSFS2024.progress", str(end).encode())
                    print(f"{done / size:.1%} ({end}/{len(files)})", flush=True)
                    offset = end
                    batch = 0
            # The normal tar exit status and file count avoid re-reading the game.
            count = int(self.private(cd + "find MSFS2024.partial -type f | wc -l"))
            require(count == len(files), f"Unexpected file count: {count}")
            self.private(cd + "test ! -e MSFS2024 && mv -T MSFS2024.partial MSFS2024")
        for key in (EXE, "steam_api64.dll", "openxr_loader.dll"):
            actual = self.private(cd + f"stat -c %s MSFS2024/{key}")
            require(int(actual) == (game / key).stat().st_size, f"Invalid {key}")
        print(self.private(cd + "du -sh MSFS2024"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["source", "status", "stage", "probe", "launch"])
    parser.add_argument("--serial")
    add_driver_options(parser)
    parser.add_argument("--diagnostics", action="store_true", help="Enable game DXGI and VKD3D logs on C:")
    parser.add_argument("--steamapps", type=Path, default=Path.home() / ".steam/steam/steamapps")
    args = parser.parse_args()
    if args.action == "source":
        steam_source(args.steamapps)
        return
    if not args.serial:
        args.serial = subprocess.check_output(["adb", "get-serialno"], text=True).strip()
    if args.action == "stage":
        for attempt in range(6):
            try:
                Pico(args.serial).stage(args.steamapps)
                return
            except subprocess.CalledProcessError as exc:
                if attempt == 5 or exc.returncode not in (1, 255):
                    raise
                adb = ["adb", "-s", args.serial]
                if exc.returncode == 1 and subprocess.run(adb + ["get-state"], capture_output=True).returncode == 0:
                    raise
                print("USB interrupted, waiting to retry from last completed batch.", flush=True)
                subprocess.run(adb + ["wait-for-device"], check=True, timeout=60)
    pico = Pico(args.serial)
    if args.action in ("probe", "launch"):
        pico.launch(args.action == "probe", args.diagnostics, args.turnip_v41)
    else:
        pico.status()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"phase1: {exc}")
