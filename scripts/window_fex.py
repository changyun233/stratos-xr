#!/usr/bin/env python3
"""Opt-in FEX experiment in the existing isolated PICO window container."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

if __package__:
    from .phase1 import WINDOW, shortcut
    from .window_pages import APP, CHECK, DRIVE, HOME, IDLE, ROOT, SHORTCUT
else:
    from phase1 import WINDOW, shortcut
    from window_pages import APP, CHECK, DRIVE, HOME, IDLE, ROOT, SHORTCUT

BASE = DRIVE + "/stratos-xr"
TARGET = DRIVE + "/windows/system32/libarm64ecfex.dll"
SAVE = HOME + "/.window-fex"
PROBE = "StratosReuseProbe"
BINARY = Path("fexbuild/Bin/libarm64ecfex.dll")
DESKTOP = DRIVE + "/users/xuser/Desktop/"
READY = CHECK + IDLE + """
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test -z "$(pidof wineserver || true)"
"""


def private(cmd, data=None):
    return subprocess.check_output(["adb", "shell", "-T", shlex.join(
        ["run-as", APP, "sh", "-ec", READY + cmd])], input=data)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def runtime(action):
    # Do not depend on a reproducible build timestamp to restore the backup.
    guard = f"""
test -f {TARGET} && test ! -L {TARGET} && test ! -L {SAVE} || exit 1
mkdir -p {SAVE}
digest() {{ sha256sum "$1" | cut -d' ' -f1; }}
t={TARGET}
b={SAVE}/original.dll
m={SAVE}/installed
test ! -L "$b" && test ! -L "$m" && test ! -L "$b.sha256" || exit 1
"""
    if action == "restore":
        private(guard + """
test -s "$b" && test -s "$m" && test -s "$b.sha256" || exit 1
test "$(digest "$t")" = "$(cat "$m")"
test "$(digest "$b")" = "$(cat "$b.sha256")"
tmp=$(mktemp "$t.XXXXXX")
cp -p "$b" "$tmp"
test "$(digest "$tmp")" = "$(digest "$b")"
mv -f "$tmp" "$t"
""")
        return
    baseline = sha((ROOT / "build/fibers/current" / BINARY).read_bytes())
    new = (ROOT / "build/fibers/window-current" / BINARY).read_bytes()
    if sha(new) == baseline or new[64:81] != b"Wine builtin DLL\0" or b"FEX_REUSEDEBUGBUFFER\0" not in new:
        raise ValueError("Build the alternate emulator first")
    private(guard + f"""
test "$(digest "$t")" = {baseline}
if test ! -e "$b"; then cp -p "$t" "$b"; fi
test "$(digest "$b")" = {baseline}
echo {baseline} > "$b.sha256"
tmp=$(mktemp "$t.XXXXXX")
cat >"$tmp"
chmod 700 "$tmp"
test "$(digest "$tmp")" = {sha(new)}
echo {sha(new)} >"$m"
mv -f "$tmp" "$t"
""", new)


def stage(path, data):
    # Repeated runs may reuse only byte-identical experiment files.
    private(f"""
test ! -L {path}
if test -e {path}; then
    cat >/dev/null
else
    tmp=$(mktemp {BASE}/stage.XXXXXX)
    cat >"$tmp"
    test "$(sha256sum "$tmp" | cut -d' ' -f1)" = {sha(data)}
    mv -n "$tmp" {path}
fi
test -f {path} && test "$(sha256sum {path} | cut -d' ' -f1)" = {sha(data)}
""", data)


def variant(data):
    env = [x for x in data.splitlines() if x.startswith(b"envVars=")]
    old = b"FEX_APP_CONFIG=C:/stratos-xr/fex-window.json"
    if (len(env) != 1 or b"stratosWindow=1" not in data.splitlines()
            or b"mapMergeShim=1" not in data.splitlines() or b"StratosUITest.exe" not in data
            or env[0].count(b"FEX_APP_CONFIG=") != 1 or old not in env[0][8:].split()
            or env[0].count(b"FEX_MAXINST=") != 1 or b"FEX_MAXINST=500" not in env[0][8:].split()
            or b"FEX_REUSEDEBUGBUFFER=" in env[0] or b"FEX_DISKCACHE=" in env[0]
            or b"libstratos_pages.so" not in env[0] or b"libmap_merge_shim.so" not in env[0]):
        raise ValueError("Expected the cache-enabled isolated window with page sharing")
    new = env[0].replace(old, b"FEX_APP_CONFIG=C:/stratos-xr/fex-reuse.json")
    return data.replace(env[0], new, 1)


def prepare():
    digest = sha((ROOT / "build/fibers/window-current" / BINARY).read_bytes())
    private(f"""test "$(sha256sum {TARGET} | cut -d' ' -f1)" = {digest}""")
    desktop = variant(private("cat " + SHORTCUT))
    config = json.loads((ROOT / "configs/fex-window.json").read_bytes())
    if config != json.loads(private(f"cat {BASE}/fex-window.json")):
        raise ValueError("Unexpected baseline FEX config")
    game = config["AppOverrides"]["FlightSimulator2024.exe"]
    game.update(ReuseDebugBuffer="1", DiskCachePath="C:/stratos-xr/fex-reuse/")
    private(f"test ! -L {BASE}/fex-reuse && mkdir -p {BASE}/fex-reuse")
    stage(f"{BASE}/fex-reuse.json", (json.dumps(config, indent=2) + "\n").encode())
    stage(DESKTOP + "StratosReuse.desktop", desktop)


def probe(enabled):
    name = PROBE + ("On" if enabled else "Off")
    desktop = shortcut(4, True, host=PROBE + ".exe",
                       extra_env={"FEX_REUSEDEBUGBUFFER": str(int(enabled)), "WINEDEBUG": "-all",
                                  "FEX_TSOENABLED": "1", "FEX_MULTIBLOCK": "1", "FEX_MAXINST": "500"})
    stage(BASE + "/" + PROBE + ".exe", (ROOT / "build" / (PROBE + ".exe")).read_bytes())
    stage(DESKTOP + name + ".desktop", desktop)
    report = BASE + "/reuse-probe.txt"
    directory = private(f"test ! -L {report}; : >{report}; pwd").decode().strip()
    subprocess.run(["adb", "shell", "am", "start", "-W", "-n", WINDOW, "--ei", "container_id", "4",
                    "--es", "shortcut_path", directory + "/" + DESKTOP + name + ".desktop",
                    "--es", "shortcut_name", name], check=True)
    for _ in range(35):
        time.sleep(1)
        result = subprocess.check_output(["adb", "shell", "-T", "run-as", APP, "cat", report])
        match = re.fullmatch(rb"start\nresult=pass hits=128 calls=576 elapsedMs=(\d+)\n", result)
        if match:
            print(name, "passed in", int(match[1]), "ms")
            return
    raise ValueError("No complete passing context probe")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "restore", "reuse", "probe-on", "probe-off"])
    args = parser.parse_args()
    try:
        if args.action == "reuse":
            prepare()
        elif args.action.startswith("probe-"):
            probe(args.action == "probe-on")
        else:
            runtime(args.action)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
