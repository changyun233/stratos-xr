#!/usr/bin/env python3
"""Audit or rebind the private xuser-4 desktop preloads after an APK update."""
import argparse
from base64 import b64decode, b64encode
from dataclasses import dataclass
import json
import os
from pathlib import PurePosixPath
import re
import shlex
import subprocess

if __package__:
    from . import window_1080, window_fex, window_pages
else:
    import window_1080
    import window_fex
    import window_pages


APP, HOME, DRIVE, PAGES = window_pages.APP, window_pages.HOME, window_pages.DRIVE, window_pages.PAGES
DESKTOP = window_fex.DESKTOP.rstrip("/")
SAVE = HOME + "/.window-rebind"
SHIM = "libmap_merge_shim.so"
PAGE_LIB = window_pages.LIB.name
TARGETS = ("StratosUITest.desktop", "StratosView.desktop", "Stratos1080.desktop")
PRIVATE_PATHS = (f"/data/user/0/{APP}", f"/data/data/{APP}")
APP_PATH = r"/data/app/(?:~~[A-Za-z0-9_-]+={0,2}/)?com[.]winlator[.]cmod-[A-Za-z0-9_-]+={0,2}"
LIBDIR = re.compile(APP_PATH + r"/lib/arm64")
BASE_APK = re.compile(APP_PATH + r"/base[.]apk")
DIGEST = re.compile(r"[a-f0-9]{64}")
IDENTITY = re.compile(r"[0-9]+:[0-9]+:[0-9]+:[0-7]+:1:[1-9][0-9]{0,4}:[0-9]+:[0-9]+")
MAX_DESKTOP = 16384
q = shlex.quote
sha = window_fex.sha


@dataclass(frozen=True)
class Saved:
    identity: str
    data: bytes


def apk_base(output):
    lines = output.decode("ascii").splitlines()
    if not lines or any(not line.startswith("package:") for line in lines):
        raise ValueError("Invalid Android package path report")
    paths = [line.removeprefix("package:") for line in lines]
    base = [path for path in paths if BASE_APK.fullmatch(path)]
    if len(base) != 1 or len(paths) != len(set(paths)):
        raise ValueError("Expected one installed base APK for com.winlator.cmod")
    parent = str(PurePosixPath(base[0]).parent)
    split = re.compile(re.escape(parent) + r"/split_[A-Za-z0-9_.-]+[.]apk")
    if any(path != base[0] and not split.fullmatch(path) for path in paths):
        raise ValueError("APK splits do not belong to the same install directory")
    return base[0]


def parse_desktop(data):
    if not data or len(data) > MAX_DESKTOP or re.search(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)", data):
        raise ValueError("Invalid managed desktop encoding or size")
    data.decode("utf-8")
    sections = {}
    current = None
    for line in data.splitlines():
        if not line.strip() or line.lstrip().startswith(b"#"):
            continue
        if line in (b"[Desktop Entry]", b"[Extra Data]"):
            if line in sections:
                raise ValueError("Duplicate managed desktop section")
            current = sections[line] = {}
            continue
        key, sep, value = line.partition(b"=")
        if current is None or not sep or not re.fullmatch(rb"[A-Za-z0-9_]+", key) or key in current:
            raise ValueError("Unrecognized or duplicate managed desktop field")
        current[key] = value
    if list(sections) != [b"[Desktop Entry]", b"[Extra Data]"]:
        raise ValueError("Expected the two managed desktop sections")
    return sections[b"[Desktop Entry]"], sections[b"[Extra Data]"]


def rebind(data, name, appdir, native):
    if name not in TARGETS or appdir not in PRIVATE_PATHS or not LIBDIR.fullmatch(native):
        raise ValueError("Unsupported desktop target or package path")
    entry, extra = parse_desktop(data)
    exe = b"StratosUITest.exe"
    approved_exec = {b"wine " + exe, *(b"wine C:" + b"\\" * n + b"stratos-xr" + b"\\" * n + exe for n in (1, 2, 4))}
    size = b"1920x1080" if name == TARGETS[2] else b"1280x720"
    if (entry.get(b"Type") != b"Application" or entry.get(b"Exec") not in approved_exec
            or entry.get(b"StartupWMClass", exe) != exe
            or any(extra.get(k) != v for k, v in {
                b"mapMergeShim": b"1", b"stratosWindow": b"1", b"container_id": b"4", b"screenSize": size,
            }.items())):
        raise ValueError("Unrecognized isolated window desktop identity")
    env = extra.get(b"envVars", b"")
    if b"\t" in env:
        raise ValueError("Unexpected tab in desktop environment")
    fields = env.split(b" ")
    keys = window_1080.environment_keys(fields)
    values = dict(field.split(b"=", 1) for field in fields)
    config = b"fex-window.json" if name == TARGETS[0] else b"fex-view.json"
    if (values.get(b"FEX_APP_CONFIG") != b"C:/stratos-xr/" + config
            or values.get(b"FEX_MAXINST") != b"500"
            or values.get(b"DXVK_CONFIG") != b"dxgi.maxDeviceMemory=4096;dxgi.maxSharedMemory=5120"
            or any(not re.fullmatch(rb"[A-Z_][A-Z0-9_]*", key) for key in keys)
            or keys.intersection({b"GUEST_PROGRAM_LAUNCHER_COMMAND", b"FEX_DISKCACHE", b"FEX_REUSEDEBUGBUFFER"})
            or any(key.startswith(b"LD_") and key != b"LD_PRELOAD" for key in keys)):
        raise ValueError("Unrecognized managed window environment")
    preload = values.get(b"LD_PRELOAD", b"").split(b":")
    image = (appdir + "/files/imagefs/usr/lib").encode()
    pages = (appdir + "/" + PAGES).encode()
    if (len(preload) != 4 or preload[:2] != [image + b"/libandroid-sysvshm.so", image + b"/libevshim.so"]
            or preload[3] != pages + b"/" + PAGE_LIB.encode()
            or values.get(b"STRATOS_PAGE_DIR") != pages or not preload[2].endswith(b"/" + SHIM.encode())):
        raise ValueError("Expected the exact managed four-library preload and private page directory")
    old = preload[2].removesuffix(b"/" + SHIM.encode()).decode("ascii")
    if not LIBDIR.fullmatch(old):
        raise ValueError("Saved map merge shim is outside the Winlator package")
    updated = env.replace(preload[2], (native + "/" + SHIM).encode(), 1)
    row = b"envVars=" + env
    if data.splitlines().count(row) != 1 or env.count(preload[2]) != 1:
        raise ValueError("Ambiguous managed library path")
    return b"".join(b"envVars=" + updated + line[len(row):] if line.rstrip(b"\r\n") == row else line
                    for line in data.splitlines(keepends=True))


def plan(saved, appdir, native):
    if TARGETS[0] not in saved or set(saved) - set(TARGETS):
        raise ValueError("Expected the marked Stratos UI test desktop")
    rebound = {}
    for name in TARGETS:
        if name not in saved:
            continue
        try:
            rebound[name] = rebind(saved[name].data, name, appdir, native)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from None
    ui, view, native1080 = (rebound.get(name) for name in TARGETS)
    if view is not None and view != window_fex.variant(ui, "view"):
        raise ValueError("Saved View differs from the managed UI test variant")
    if native1080 is not None and (view is None or native1080 != window_1080.shortcut(view)):
        raise ValueError("Saved 1080 desktop differs from the managed View derivative")
    return {name: data for name, data in rebound.items() if saved[name].data != data}


def shell_guard(base, expected_sha):
    native = str(PurePosixPath(base).parent / "lib/arm64")
    shim = native + "/" + SHIM
    dirs = " ".join(q(str(path)) for path in reversed(list(PurePosixPath(DESKTOP).parents)[:-1]))
    native_dirs = " ".join(q(str(path)) for path in reversed(PurePosixPath(shim).parents)
                           if str(path).startswith("/data/app"))
    return f"""
set -eu
set -o pipefail
umask 077
owner=$(id -u)
appdir=$(pwd -P)
case "$appdir" in {PRIVATE_PATHS[0]}|{PRIVATE_PATHS[1]}) ;; *) exit 1;; esac
for dir in {dirs} {q(DESKTOP)}; do test -d "$dir" && test ! -L "$dir" || exit 1; done
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test -f {HOME}/.stratos-ui-test && test ! -L {HOME}/.stratos-ui-test || exit 1
test -d {DRIVE}/stratos-xr && test ! -L {DRIVE}/stratos-xr || exit 1
test -s {DRIVE}/stratos-xr/MSFS2024.build && test ! -L {DRIVE}/stratos-xr/MSFS2024.build || exit 1

digest() {{ sha256sum "$1" | cut -d ' ' -f 1; }}
identity() {{ stat -c '%d:%i:%u:%a:%h:%s:%Y:%Z' "$1"; }}
plain() {{
    test -f "$1" && test ! -L "$1" &&
    test "$(stat -c '%u:%h' "$1")" = "$owner:1"
}}
idle() {{
    # Only the current run-as shell and its own ps/awk children may use this UID.
    ps -A -o UID,PID,PPID | awk -v self=$$ -v owner="$owner" '
        NR == 1 {{ if ($1 != "UID" || $2 != "PID" || $3 != "PPID") exit 2; next }}
        NF != 3 || $1 !~ /^[0-9]+$/ || $2 !~ /^[0-9]+$/ || $3 !~ /^[0-9]+$/ {{ exit 2 }}
        $1 == owner && $2 == self {{ known = 1 }}
        $1 == owner && $2 != self && $3 != self {{ busy = 1 }}
        END {{ if (!known || busy) exit 1 }}
    ' || {{ echo 'Exit Winlator and all processes in its UID before rebinding.' >&2; exit 1; }}
}}
package() {{
    paths=$(pm path --user 0 {APP})
    test "$(printf '%s\\n' "$paths" | grep -c '/base[.]apk$')" = 1
    printf '%s\\n' "$paths" | grep -Fxq {q('package:' + base)}
    for d in {native_dirs}; do
        test -d "$d" && test ! -L "$d" || exit 1
    done
    test -f {q(shim)} && test ! -L {q(shim)} && test -r {q(shim)} || exit 1
    native_info=$(identity {q(shim)})
    test "$(od -An -tx1 -N7 {q(shim)} | tr -d ' \\n')" = 7f454c46020101
    test "$(od -An -tx1 -j16 -N4 {q(shim)} | tr -d ' \\n')" = 0300b700
    test "$(digest {q(shim)})" = {expected_sha}
    test ! -L {q(shim)} && test "$(identity {q(shim)})" = "$native_info" || exit 1
}}
idle
package
"""


def capture_shell():
    return f"""
printf '%s\\n' "$appdir"
for name in {' '.join(TARGETS)}; do
    file={DESKTOP}/"$name"
    test ! -L "$file"
    if ! test -e "$file"; then printf '%s\\n' absent; continue; fi
    plain "$file"
    info=$(identity "$file")
    size=$(stat -c '%s' "$file")
    test "$size" -gt 0 && test "$size" -le {MAX_DESKTOP} || exit 1
    value=$(base64 "$file" | tr -d '\\n')
    value_digest=$(printf '%s' "$value" | base64 -d | sha256sum | cut -d ' ' -f 1)
    plain "$file" && test "$(identity "$file")" = "$info" && test "$(digest "$file")" = "$value_digest" || exit 1
    printf '%s\\n%s\\n' "$info" "$value"
done
idle
package
"""


def parse_capture(output):
    lines = iter(output.decode("ascii").splitlines())
    appdir = next(lines, "")
    if appdir not in PRIVATE_PATHS:
        raise ValueError("Unexpected private data directory")
    saved = {}
    for name in TARGETS:
        info = next(lines, "")
        if info == "absent":
            continue
        if not IDENTITY.fullmatch(info):
            raise ValueError("Invalid private desktop file identity")
        data = b64decode(next(lines, ""), validate=True)
        if not 0 < len(data) <= MAX_DESKTOP or len(data) != int(info.split(":")[5]):
            raise ValueError("Private desktop changed while being read")
        saved[name] = Saved(info, data)
    if next(lines, None) is not None:
        raise ValueError("Unexpected private desktop report")
    return appdir, saved


def snapshot_checks(saved):
    checks = []
    for name in TARGETS:
        path = q(DESKTOP + "/" + name)
        if name in saved:
            item = saved[name]
            checks.append(f"same {path} {q(item.identity)} {sha(item.data)}")
        else:
            checks.append(f"test ! -e {path} && test ! -L {path} || exit 1")
    return "\n".join(checks)


def transaction_shell(saved, changes):
    names = " ".join(changes)
    checks = snapshot_checks(saved)
    setup = []
    for name, data in changes.items():
        old = sha(saved[name].data)
        setup.append(f"""
name={q(name)}
file={q(DESKTOP + "/" + name)}
cp -p "$file" "$run/before/$name"
plain "$run/before/$name"
test "$(digest "$run/before/$name")" = {old}
cp -p "$file" "$run/after/$name"
IFS= read -r encoded
printf '%s' "$encoded" | base64 -d > "$run/after/$name"
plain "$run/after/$name"
test "$(stat -c '%a' "$file")" = "$(stat -c '%a' "$run/after/$name")"
test "$(digest "$run/after/$name")" = {sha(data)}
if test -e "$state/first/$name" || test -L "$state/first/$name"; then
    first="$state/first/$name"
    protected_dir "$first"
    plain "$first/desktop"
    plain "$first/sha256"
    test "$(digest "$first/desktop")" = "$(cat "$first/sha256")"
else
    first="$run/first-$name"
    mkdir "$first"
    cp -p "$run/before/$name" "$first/desktop"
    printf '%s\\n' {old} > "$first/sha256"
    test "$(digest "$first/desktop")" = {old}
    mv -T "$first" "$state/first/$name"
fi
""")
    commits = "\n".join(f"""
idle
same {q(DESKTOP + "/" + name)} {q(saved[name].identity)} {sha(saved[name].data)}
mv -fT "$run/after/{name}" {q(DESKTOP + "/" + name)}
test "$(digest {q(DESKTOP + "/" + name)})" = {sha(changes[name])}
""" for name in changes)
    rollback = "\n".join(f"""
file={q(DESKTOP + "/" + name)}
plain "$file"
current=$(digest "$file")
if test "$current" = {sha(changes[name])}; then
    idle
    test "$(digest "$run/before/{name}")" = {sha(saved[name].data)}
    cp -p "$run/before/{name}" "$run/rollback-{name}"
    mv -fT "$run/rollback-{name}" "$file"
elif test "$current" != {sha(saved[name].data)}; then
    failed=1
fi
""" for name in changes)
    return f"""
state={q(SAVE)}
protected_dir() {{
    test -d "$1" && test ! -L "$1" && test "$(stat -c '%u:%a' "$1")" = "$owner:700"
}}
same() {{ plain "$1" && test "$(identity "$1")" = "$2" && test "$(digest "$1")" = "$3" || exit 1; }}
{checks}
if ! test -e "$state"; then mkdir "$state"; fi
protected_dir "$state"
test "$(stat -c '%d' "$state")" = "$(stat -c '%d' {q(DESKTOP)})"
lock="$state/lock"
mkdir "$lock"
run=
committing=0
finish() {{
    status=$?
    trap - EXIT
    if test "$status" -ne 0 && test "$committing" = 1; then
        failed=0
        (
            set -e
            idle
            {rollback}
            test "$failed" = 0
        ) || {{
            echo 'Rebind interrupted during commit. Close Winlator and inspect the retained transaction.' >&2
            exit 1
        }}
    fi
    rmdir "$lock"
    exit "$status"
}}
trap finish EXIT
trap 'exit 1' HUP INT TERM
if ! test -e "$state/first"; then mkdir "$state/first"; fi
protected_dir "$state/first"
run=$(mktemp -d "$state/txn.XXXXXX")
mkdir "$run/before" "$run/after"
{"".join(setup)}
idle
package
{checks}
committing=1
{commits}
idle
package
printf '%s\\n' {q(names)} > "$run/committed"
committing=0
printf '%s\\n' "${{run##*/}}"
"""


class Device:
    def __init__(self, serial):
        self.adb = ["adb", "-s", serial] if serial else ["adb"]

    def shell(self, cmd, data=None):
        return subprocess.check_output([*self.adb, "shell", "-T", cmd], input=data)

    def private(self, cmd, data=None):
        return self.shell(shlex.join(["run-as", APP, "sh", "-ec", cmd]), data)


def run(device, shim_sha, *, apply=False):
    if not DIGEST.fullmatch(shim_sha):
        raise ValueError("Provide the trusted new APK's ARM64 shim SHA-256")
    base = apk_base(device.shell(f"pm path --user 0 {APP}"))
    native = str(PurePosixPath(base).parent / "lib/arm64")
    guard = shell_guard(base, shim_sha)
    appdir, saved = parse_capture(device.private(guard + capture_shell()))
    changes = plan(saved, appdir, native)
    report = {"mode": "apply" if apply else "audit", "shim_sha256": shim_sha,
              "desktops": {name: "stale" if name in changes else "current" if name in saved else "absent"
                           for name in TARGETS}}
    if apply and changes:
        data = b"".join(b64encode(updated) + b"\n" for updated in changes.values())
        backup = device.private(guard + transaction_shell(saved, changes), data).decode("ascii").strip()
        if not re.fullmatch(r"txn[.][A-Za-z0-9]{6}", backup):
            raise ValueError("Unexpected backup transaction response")
        report["backup"] = SAVE + "/" + backup
        report["first_backup"] = SAVE + "/first"
        report["desktops"].update(dict.fromkeys(changes, "rebound"))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default=os.environ.get("ANDROID_SERIAL"))
    parser.add_argument("--shim-sha256", required=True, help="trusted SHA-256 of the new APK's ARM64 map merge shim")
    parser.add_argument("--apply", action="store_true", help="write only validated changes; default is read-only audit")
    args = parser.parse_args(argv)
    try:
        report = run(Device(args.serial), args.shim_sha256, apply=args.apply)
    except subprocess.CalledProcessError:
        parser.exit(1, "Package, idle state, shortcut or backup validation failed. No success was reported.\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, str(exc) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
