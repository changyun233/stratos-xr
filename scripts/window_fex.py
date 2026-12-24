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
BUILDS = {"reuse": "window-current", "view": "view-current", "compact": "current"}
LIFETIME_BUILD = "lifetime-current"
HELPER_BUILD = "helper64-current"
CACHE_STATS_BUILD = "cache-stats-current"
L1_LAYOUT_BUILD = "l1-layout-current"
L1_LAYOUT_SHA256 = "ea735adbcee88780f06ec05ef1e2b84ac5a88d95ebc405a363c21984dc9c1f71"
LINK_STATS_BUILD = "link-stats-current"
LINK_STATS_SHA256 = "fb16e4ac8169a996e2f42a26bf446c62f2b839e7de7155fd8e222040223cce54"
LINK_STATS_MARKER = b"STRATOS_FEX_LINK_STATS\0"
FEX_COLLECT_BUILD = "fex-collect-current"
FEX_COLLECT_SHA256 = "e1cb7d6ad50394690e01339420d4be0b33308ed7a27b61931971055efd6e2d8f"
FEX_COLLECT_ENV = b"FEX_RPMALLOC_EXIT_COLLECT"
FEX_COLLECT_MARKER = FEX_COLLECT_ENV + b"\0"
EXEC_BUILD = "private-exec-current"
EXEC_SHA256 = "03159f369a4e87c7c4ee9b6da5aaf7f229dadebdf086aac582731a98b343b63a"
EXEC_ENV = b"STRATOS_FEX_EXEC_PAGES"
ORYON_IR_BUILD = "oryon-ir-current"
ORYON_IR_SHA256 = "73b1a66d6074c72e70351acc259f93f5b6109f4608519188bb4b7f0ff5eb036e"
ORYON_JIT_BUILD = "oryon-jit-current"
ORYON_JIT_SHA256 = "c3a42af2fe06494264f3af548431530bcb5f2cde200428a584e717e210c84d1f"
ORYON_RECYCLE_BUILD = "oryon-recycle-current"
ORYON_RECYCLE_SHA256 = "9e708ff42e2e6965345867cd15d87e11d6e63241827517eb193730bb3d7da543"
ORYON_10X_BUILD = "oryon-10x-current"
ORYON_10X_SHA256 = "60e880f7f93fb388da3067faf92cbab4e4272f64363d4360d1c66160a5e2ef87"
ORYON_VOL_BUILD = "oryon-vol-current"
ORYON_VOL_SHA256 = "2f571892421728d7f5aa0b90ce5be16e42dfab3e79515d74dda2567ce0eb5579"
ORYON_10X_FOC_BINARY = Path("fexbuild/Bin/FEXOfflineCompiler64.exe")
ORYON_10X_FOC_SHA256 = "40f9ab48b0515fd691ee65f2513ed2922ba4125ac95fc78e6b15b6bb9bdc7a3a"
CAUSES_BUILD = "profile-causes-current"
CAUSES_SHA256 = "d59019586f7b653c289a4ff32905037a79f1ff99bcf29d9e18d35197b9ac810b"
PROFILE_BUILD = "profile-stats-current"
PROFILE_SHA256 = "b4553cf045e194830f7cd78a4c26e34de8c283286b347967c5d539bd32d35092"
PROFILE_ENV = b"STRATOS_FEX_PROFILE_STATS"
IR_FILE = BASE + "/window-ir-v1.bin"
PROFILE_FILE = BASE + "/window-profile-stats-v1.bin"
CORE_LTO_BUILD = "core-lto-current"
CORE_LTO_SHA256 = "165b3c80b019314b4a224566a376a0d75ce5fd2fc6ba14d58a9b0bde3919ca2e"
HELPER_SHA256 = "c99c3bb132b763db92eb79fdf3d04f3789cfe6de5e7f9b5a753e89d4a06e381b"
VIEW_SHA256 = "1934e9f98b319cdd1d3dc0d3bb51009a3f716fc7256b6f62e37fe9640e47327e"
LIFETIME_SHA256 = "14e3312c088d987b50e6686fb50ffa4335ee827ec7be39c1c4602175cbca22c5"
CACHE_STATS_SHA256 = "da71345c2440f694163da5a507ba72f21273e01b7a87df1047865c55ec677771"
CACHE_STATS_MARKER = b"STRATOS_FEX_CACHE_STATS\0"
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


def lifetime_binary(mode):
    name, expected = {
        "view": ("fibers/" + BUILDS["view"], VIEW_SHA256),
        "lifetime": ("fibers/" + LIFETIME_BUILD, LIFETIME_SHA256),
        "helper": ("fibers/" + HELPER_BUILD, HELPER_SHA256),
        "cache-stats": (CACHE_STATS_BUILD, CACHE_STATS_SHA256),
        "l1-layout": (L1_LAYOUT_BUILD, L1_LAYOUT_SHA256),
        "link-stats": (LINK_STATS_BUILD, LINK_STATS_SHA256),
        "collect": (FEX_COLLECT_BUILD, FEX_COLLECT_SHA256),
        "core-lto": (CORE_LTO_BUILD, CORE_LTO_SHA256),
        "profile-stats": (PROFILE_BUILD, PROFILE_SHA256),
        "profile-causes": (CAUSES_BUILD, CAUSES_SHA256),
        "private-exec": (EXEC_BUILD, EXEC_SHA256),
        "oryon-ir": (ORYON_IR_BUILD, ORYON_IR_SHA256),
        "oryon-jit": (ORYON_JIT_BUILD, ORYON_JIT_SHA256),
        "oryon-recycle": (ORYON_RECYCLE_BUILD, ORYON_RECYCLE_SHA256),
        "oryon-10x": (ORYON_10X_BUILD, ORYON_10X_SHA256),
        "oryon-vol": (ORYON_VOL_BUILD, ORYON_VOL_SHA256),
    }[mode]
    data = (ROOT / "build" / name / BINARY).read_bytes()
    if (sha(data) != expected or not data.startswith(b"MZ")
            or data[64:81] != b"Wine builtin DLL\0" or b"SetSnapshotMapper" not in data
            or (mode in ("cache-stats", "link-stats") and CACHE_STATS_MARKER not in data)
            or (mode == "link-stats" and LINK_STATS_MARKER not in data)
            or (mode in ("profile-stats", "profile-causes", "private-exec", "oryon-10x", "oryon-vol", "oryon-recycle", "oryon-jit", "oryon-ir") and PROFILE_ENV + b"\0" not in data)
            or (mode in ("private-exec", "oryon-10x", "oryon-vol", "oryon-recycle", "oryon-jit", "oryon-ir") and EXEC_ENV + b"\0" not in data)
            or (mode == "collect" and FEX_COLLECT_MARKER not in data)):
        raise ValueError(f"Unexpected {mode} emulator for the lifetime comparison")
    return data


def switch_lifetime(guard, mode):
    # Check the rollback build before switching away from view. Rollback itself
    # remains possible using the pinned digest if the candidate file disappears.
    view = lifetime_binary("view")
    new = lifetime_binary(mode) if mode != "view" else view
    if mode in ("helper", "cache-stats", "link-stats", "l1-layout", "collect", "core-lto", "profile-stats", "profile-causes", "private-exec", "oryon-10x", "oryon-vol", "oryon-recycle", "oryon-jit", "oryon-ir"):
        lifetime_binary("lifetime")
    if mode in ("core-lto", "profile-stats", "profile-causes", "private-exec", "oryon-10x", "oryon-vol", "oryon-recycle", "oryon-jit", "oryon-ir"):
        accepted = "|".join((LIFETIME_SHA256, sha(new)))
    else:
        accepted = "|".join((VIEW_SHA256, LIFETIME_SHA256, HELPER_SHA256, CACHE_STATS_SHA256, LINK_STATS_SHA256,
                             L1_LAYOUT_SHA256, FEX_COLLECT_SHA256, CORE_LTO_SHA256, PROFILE_SHA256, CAUSES_SHA256, EXEC_SHA256,
                             ORYON_10X_SHA256, ORYON_VOL_SHA256, ORYON_RECYCLE_SHA256, ORYON_JIT_SHA256, ORYON_IR_SHA256))
    original = sha((ROOT / "build/fibers/current" / BINARY).read_bytes())
    expected = sha(new)
    private(f"""
for dir in {HOME}/.wine {DRIVE} {DRIVE}/windows {DRIVE}/windows/system32; do
    test -d "$dir" && test ! -L "$dir" || exit 1
done
""" + guard + f"""
test -f "$b" && test -f "$m" && test -f "$b.sha256" || exit 1
test "$(digest "$b")" = {original}
test "$(cat "$b.sha256")" = {original}
before=$(digest "$t")
installed=$(cat "$m")
case "$before" in {accepted}) ;; *) exit 1 ;; esac
case "$installed" in {accepted}) ;; *) exit 1 ;; esac
tmp=
record=
trap 'if test -n "$tmp"; then rm -f "$tmp"; fi; if test -n "$record"; then rm -f "$record"; fi' EXIT
tmp=$(mktemp "$t.XXXXXX")
cat >"$tmp"
chmod 700 "$tmp"
test "$(digest "$tmp")" = {expected}
record=$(mktemp "$m.XXXXXX")
printf '%s\\n' {expected} >"$record"
test ! -L "$t" && test ! -L "$m" || exit 1
test "$(digest "$t")" = "$before"
test "$(cat "$m")" = "$installed"
if test "$before" != {expected}; then mv -f "$tmp" "$t"; fi
if test "$installed" != {expected}; then mv -f "$record" "$m"; fi
""", new)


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
    compare = {"install-lifetime": "lifetime", "restore-view": "view", "install-helper": "helper",
               "install-cache-stats": "cache-stats", "install-link-stats": "link-stats",
               "install-l1-layout": "l1-layout", "install-collect": "collect", "install-core-lto": "core-lto",
               "install-profile-stats": "profile-stats", "install-profile-causes": "profile-causes",
               "install-private-exec": "private-exec", "install-oryon-10x": "oryon-10x", "install-oryon-vol": "oryon-vol",
               "install-oryon-recycle": "oryon-recycle", "install-oryon-jit": "oryon-jit", "install-oryon-ir": "oryon-ir"}
    if action in compare:
        switch_lifetime(guard, compare[action])
        return
    baseline = sha((ROOT / "build/fibers/current" / BINARY).read_bytes())
    view = action in ("install-view", "install-tuned")
    # The tuned binary is for isolated probes. Normal shortcuts still require
    # the exact view or reuse build until the comparison is complete.
    build = {"install-view": BUILDS["view"], "install-tuned": "view-tuned-current",
             "install": BUILDS["reuse"]}[action]
    new = (ROOT / "build/fibers" / build / BINARY).read_bytes()
    marker = b"SetSnapshotMapper" if view else b"FEX_REUSEDEBUGBUFFER\0"
    if sha(new) == baseline or new[64:81] != b"Wine builtin DLL\0" or marker not in new:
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


def variant(data, mode="reuse"):
    env = [x for x in data.splitlines() if x.startswith(b"envVars=")]
    old = b"FEX_APP_CONFIG=C:/stratos-xr/fex-window.json"
    if (len(env) != 1 or b"stratosWindow=1" not in data.splitlines()
            or b"mapMergeShim=1" not in data.splitlines() or b"StratosUITest.exe" not in data
            or env[0].count(b"FEX_APP_CONFIG=") != 1 or old not in env[0][8:].split()
            or env[0].count(b"FEX_MAXINST=") != 1 or b"FEX_MAXINST=500" not in env[0][8:].split()
            or b"FEX_REUSEDEBUGBUFFER=" in env[0] or b"FEX_DISKCACHE=" in env[0]
            or b"libstratos_pages.so" not in env[0] or b"libmap_merge_shim.so" not in env[0]):
        raise ValueError("Expected the cache-enabled isolated window with page sharing")
    if mode not in BUILDS:
        raise ValueError("Unknown FEX variant")
    config = f"fex-{mode}.json".encode()
    new = env[0].replace(old, b"FEX_APP_CONFIG=C:/stratos-xr/" + config)
    if mode == "compact":
        # Let the game-specific override win. All other apps keep the original limit.
        new = b"envVars=" + b" ".join(x for x in new[8:].split(b" ") if x != b"FEX_MAXINST=500")
    return data.replace(env[0], new, 1)


def helper_profile(instance, mib):
    """Use a separate config for this shortcut, sharing the unchanged game cache."""
    if type(mib) is not int or mib not in (32, 64):
        raise ValueError("Unsupported WebHelper JIT buffer target")
    env, = (line[8:] for line in instance.splitlines() if line.startswith(b"envVars="))
    old = b"FEX_APP_CONFIG=C:/stratos-xr/fex-view.json"
    if (instance.count(old) != 1 or old not in env.split() or env.count(b"FEX_APP_CONFIG=") != 1
            or b"FEX_JITBUFFERMAXSIZEMIB=" in env.upper()):
        raise ValueError("Expected original view settings")
    config = json.loads((ROOT / "configs/fex-window.json").read_bytes())
    game = config["AppOverrides"]["FlightSimulator2024.exe"]
    game.update(DiskCacheFileMapping="1", DiskCachePath="C:/stratos-xr/fex-view/")
    expected = (json.dumps(config, indent=2) + "\n").encode()
    raw = private(f'test ! -L {BASE}/fex-view.json; cat {BASE}/fex-view.json')
    if raw != expected or list(config["AppOverrides"]) != ["FlightSimulator2024.exe"]:
        raise ValueError("Unexpected baseline FEX view profile")
    config["AppOverrides"]["steamwebhelper.exe"] = {"JITBufferMaxSizeMiB": str(mib)}
    filename = f"fex-helper-{mib}.json"
    stage(f"{BASE}/{filename}", (json.dumps(config, indent=2) + "\n").encode())
    return instance.replace(old, b"FEX_APP_CONFIG=C:/stratos-xr/" + filename.encode(), 1)


def check_build(mode):
    if mode in ("lifetime", "helper", "cache-stats", "link-stats", "l1-layout", "collect", "core-lto", "profile-stats", "profile-causes", "private-exec", "oryon-10x", "oryon-vol", "oryon-recycle", "oryon-jit", "oryon-ir"):
        digest = sha(lifetime_binary(mode))
    else:
        digest = sha((ROOT / "build/fibers" / BUILDS[mode] / BINARY).read_bytes())
    guard = f"test -f {TARGET} && test ! -L {TARGET} || exit 1\n" if mode in ("collect", "core-lto", "profile-stats", "profile-causes", "private-exec", "oryon-10x", "oryon-vol", "oryon-recycle", "oryon-jit", "oryon-ir") else ""
    private(guard + f"""test "$(sha256sum {TARGET} | cut -d' ' -f1)" = {digest}""")


def require_new_profile():
    # The runtime uses FILE_CREATE. Never silently reuse data from an older process.
    private(f"test ! -e {PROFILE_FILE} && test ! -L {PROFILE_FILE} || exit 1")


def prepare(mode):
    check_build(mode)
    desktop = variant(private("cat " + SHORTCUT), mode)
    config = json.loads((ROOT / "configs/fex-window.json").read_bytes())
    if config != json.loads(private(f"cat {BASE}/fex-window.json")):
        raise ValueError("Unexpected baseline FEX config")
    game = config["AppOverrides"]["FlightSimulator2024.exe"]
    if mode == "compact":
        config["Config"]["MaxInst"] = "500"
        game["MaxInst"] = "128"
    elif mode == "view":
        game["DiskCacheFileMapping"] = "1"
        # Take a private snapshot once. Never let this experiment modify the baseline.
        private(f"""
cd {BASE}
test ! -L fex-view && test ! -L fex-msfs && test -d fex-msfs || exit 1
if test ! -e fex-view; then
    other=$(find fex-msfs ! -type f ! -type d -print)
    test -z "$other"
    tmp=$(mktemp -d snapshot.XXXXXX)
    cp -R fex-msfs/. "$tmp/"
    mv -n "$tmp" fex-view
fi
""")
    else:
        game["ReuseDebugBuffer"] = "1"
    cache = "fex-" + mode
    game["DiskCachePath"] = f"C:/stratos-xr/{cache}/"
    private(f"test ! -L {BASE}/{cache} && mkdir -p {BASE}/{cache}")
    stage(f"{BASE}/{cache}.json", (json.dumps(config, indent=2) + "\n").encode())
    stage(DESKTOP + f"Stratos{mode.title()}.desktop", desktop)


def probe(action):
    limit_test = action == "probe-limit"
    view = action == "probe-view" or limit_test
    directory_name, limit = ("limit-test", 4096) if limit_test else ("view-test", 65536)
    check_build("view" if view else "reuse")
    env = {"WINEDEBUG": "-all", "FEX_TSOENABLED": "1", "FEX_MULTIBLOCK": "1", "FEX_MAXINST": "500"}
    if view:
        name = "StratosLimitProbe" if limit_test else "StratosViewProbe"
        exe = "StratosViewProbe.exe"
        settings = "limit-probe.json" if limit_test else "view-probe.json"
        env["FEX_APP_CONFIG"] = f"C:/stratos-xr/{settings}"
        warm = bool(private(f"""
test ! -L {BASE}/{directory_name} || exit 1
mkdir -p {BASE}/{directory_name}
cd {BASE}/{directory_name}
for f in */RWCacheDB_*.foz; do
    case "$f" in *_idx.foz) continue;; esac
    if test -f "$f" && test "$(stat -c %s "$f")" -gt 16; then echo warm; fi
done
"""))
        config = {"Config": {"DiskCache": "0"}, "AppOverrides": {exe: {
            "DiskCache": "1", "DiskCachePath": f"C:/stratos-xr/{directory_name}/",
            "DiskCacheFileMapping": str(int(not limit_test)), "DiskCachePruneStaleEntries": "0",
            "DiskCacheMaxFileSize": str(limit)}}}
        stage(BASE + "/" + settings, json.dumps(config).encode())
    else:
        enabled = action == "probe-on"
        name = PROBE + ("On" if enabled else "Off")
        exe = PROBE + ".exe"
        env["FEX_REUSEDEBUGBUFFER"] = str(int(enabled))
    desktop = shortcut(4, True, host=exe, extra_env=env)
    stage(BASE + "/" + exe, (ROOT / "build" / exe).read_bytes())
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
            if view:
                check_view(warm and not limit_test, directory_name, limit)
            return
    raise ValueError("No complete passing context probe")


def check_view(expect_view, directory_name="view-test", limit=65536):
    # Only count read-only, non-executable views belonging to the synthetic test.
    result = subprocess.check_output(["adb", "shell", "-T", shlex.join([
        "run-as", APP, "sh", "-ec", CHECK + f"""
cd {BASE}/{directory_name}
set -- */RWCacheDB_*.foz
for f in "$@"; do
    case "$f" in *_idx.foz) continue;; esac
    n=$(stat -c %s "$f")
    test "$n" -gt 16 && test "$n" -le {limit} || exit 1
    echo "Probe FOZ bytes: $n"
done
p=$(ps -A -o PID,NAME | awk '/StratosViewProbe[.]exe$/ {{print $1}}')
test -n "$p"
awk '/stratos-xr\\/{directory_name}\\/.*[.]foz/ {{if ($2 !~ /^r--/) exit 1; ++n}}
     END {{print "Read-only probe views:", n+0}}' /proc/$p/maps
"""])]).decode()
    sizes = re.findall(r"^Probe FOZ bytes: (\d+)$", result, re.M)
    views = re.search(r"^Read-only probe views: (\d+)$", result, re.M)
    if len(sizes) != 1 or not 16 < int(sizes[0]) <= limit:
        raise ValueError("Expected a single probe data file within the configured limit")
    if not views or bool(int(views[1])) != expect_view:
        raise ValueError(f"Unexpected view count for {directory_name}: {result.strip()}")
    print(result.strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=("install-lifetime, install-helper, install-cache-stats and install-collect switch between the pinned builds "
                "after install-view. restore-view switches back to the pinned view build. "
                "install-core-lto switches from lifetime for explicit tests. restore recovers the original DLL."),
    )
    parser.add_argument("action", choices=["install", "install-view", "install-tuned", "install-lifetime",
                                          "install-helper", "install-cache-stats", "install-link-stats",
                                          "install-l1-layout", "install-collect", "install-core-lto", "install-profile-stats", "install-profile-causes",
                                          "install-private-exec", "install-oryon-10x", "install-oryon-vol", "install-oryon-recycle", "install-oryon-jit", "install-oryon-ir",
                                          "restore-view", "restore", *BUILDS,
                                          "probe-on", "probe-off", "probe-view", "probe-limit"])
    args = parser.parse_args()
    try:
        if args.action in BUILDS:
            prepare(args.action)
        elif args.action.startswith("probe-"):
            probe(args.action)
        else:
            runtime(args.action)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
