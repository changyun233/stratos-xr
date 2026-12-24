#!/usr/bin/env python3
"""Opt-in deployment and capture of JIT origin counters in isolated xuser-4."""

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import pico_boot, vr, window_fex as fex
else:
    import pico_boot
    import vr
    import window_fex as fex


CANDIDATE_SHA256 = "3d7fba8cd8d85e5ba8b52c9c4699e3a33714ad90d00032c046755a1afcddcd04"
OPT_IN = "STRATOS_FEX_JIT_ORIGIN"
ENV = {
    OPT_IN: "1",
    "FEX_TSOENABLED": "1",
    "FEX_VECTORTSOENABLED": "1",
    "FEX_MEMCPYSETTSOENABLED": "1",
    "FEX_HALFBARRIERTSOENABLED": "0",
    "FEX_ENABLECODECACHINGWIP": "0",
    "FEX_DISKCACHE": "0",
    "STRATOS_FEX_PROFILE_STATS": "1",
    "STRATOS_FEX_EXEC_PAGES": "1",
}
STATE = fex.SAVE + "/jit-origin"
DESKTOP = fex.DESKTOP + "StratosSteam.desktop"
COUNTERS = fex.BASE + "/window-jit-origin-v1.bin"
STEAM_LOG = fex.BASE + "/steam.txt"
FILE_BYTES = 4096
BOOT_FIELDS = ("pid", "start_ticks", "build_id", "clock", "process_created")

_PATHS = f'''
target={fex.TARGET}
state={STATE}
entry={DESKTOP}
file={COUNTERS}
digest() {{ sha256sum "$1" | cut -d' ' -f1; }}
regular() {{ test -f "$1" && test ! -L "$1"; }}
'''
_BASELINE = f'''
test -d {fex.SAVE} && test ! -L {fex.SAVE}
regular {fex.SAVE}/installed
test "$(cat {fex.SAVE}/installed)" = {fex.ORYON_10X_SHA256}
for dir in {fex.HOME}/.wine {fex.DRIVE} {fex.DRIVE}/windows {fex.DRIVE}/windows/system32; do
    test -d "$dir" && test ! -L "$dir"
done
regular "$target"
'''
_OWNED = f'''
test -d "$state" && test ! -L "$state"
regular "$state/fex.before"
test "$(digest "$state/fex.before")" = {fex.ORYON_10X_SHA256}
regular "$state/shortcut.before"
regular "$state/candidate.sha256"
candidate=$(cat "$state/candidate.sha256")
'''


@dataclass(frozen=True)
class Deployment:
    name: str
    sha256: str
    counter_file: str
    peer_file: str
    required_flags: tuple[str, ...]

    @property
    def paths(self):
        return (_PATHS.replace(f"state={STATE}\n", f"state={fex.SAVE}/{self.name}\n")
                .replace(f"file={COUNTERS}\n", f"file={self.counter_file}\n")
                + f"peer={self.peer_file}\n")

    @property
    def empty_peer(self):
        return 'test ! -e "$peer" && test ! -L "$peer"\n'


def _deployment(variant):
    if variant is None:
        return _PATHS, CANDIDATE_SHA256, ""
    return variant.paths, variant.sha256, variant.empty_peer


def pinned_candidate(path, *, variant=None):
    _, digest, _ = _deployment(variant)
    if digest is None:
        raise ValueError("No verified JIT diagnostic build has been pinned")
    data = path.read_bytes()
    opts = (OPT_IN,) if variant is None else variant.required_flags
    markers = (*[flag.encode() for flag in opts], fex.PROFILE_ENV, fex.EXEC_ENV)
    if (fex.sha(data) != digest or data[:2] != b"MZ"
            or data[64:81] != b"Wine builtin DLL\0" or any(marker + b"\0" not in data for marker in markers)):
        raise ValueError("JIT origin PE does not match the pinned ARM64EC builtin")
    return data


def stage(path, *, variant=None):
    paths, digest, peer = _deployment(variant)
    data = pinned_candidate(path, variant=variant)
    fex.private(paths + _BASELINE + peer + f'''
regular "$entry"
test "$(digest "$target")" = {fex.ORYON_10X_SHA256}
test ! -e "$file" && test ! -L "$file"
test ! -e {fex.PROFILE_FILE} && test ! -L {fex.PROFILE_FILE}
test ! -e "$state" && test ! -L "$state"
mkdir "$state"
cp -p "$target" "$state/fex.before"
cp -p "$entry" "$state/shortcut.before"
printf '%s\\n' {digest} > "$state/candidate.sha256"
tmp=$(mktemp "$target.origin.XXXXXXXX")
trap 'rm -f "$tmp"' EXIT
cat > "$tmp"
chmod 700 "$tmp"
test "$(digest "$tmp")" = {digest}
test "$(digest "$target")" = {fex.ORYON_10X_SHA256}
cmp -s "$entry" "$state/shortcut.before"
test -z "$(pidof wineserver || true)"
mv -f "$tmp" "$target"
''', data)


def require_staged(*, variant=None):
    paths, digest, peer = _deployment(variant)
    if digest is None:
        raise ValueError("No verified JIT origin build has been pinned")
    fex.private(paths + _BASELINE + _OWNED + peer + f'''
regular "$entry"
test "$candidate" = {digest}
test "$(digest "$target")" = "$candidate"
test ! -e "$file" && test ! -L "$file"
test ! -e {fex.PROFILE_FILE} && test ! -L {fex.PROFILE_FILE}
cmp -s "$entry" "$state/shortcut.before"
test ! -e "$state/shortcut.launch" && test ! -L "$state/shortcut.launch"
''')


def publish_shortcut(data, *, variant=None):
    require_staged(variant=variant)
    paths, digest, peer = _deployment(variant)
    fex.private(paths + _BASELINE + _OWNED + peer + f'''
test "$candidate" = {digest}
test "$(digest "$target")" = "$candidate"
cmp -s "$entry" "$state/shortcut.before"
test ! -e "$state/shortcut.launch" && test ! -L "$state/shortcut.launch"
tmp=$(mktemp "$entry.origin.XXXXXXXX")
trap 'rm -f "$tmp"' EXIT
cat > "$tmp"
test "$(digest "$tmp")" = {fex.sha(data)}
cp -p "$tmp" "$state/shortcut.launch"
cmp -s "$entry" "$state/shortcut.before"
test -z "$(pidof wineserver || true)"
mv -f "$tmp" "$entry"
''', data)


def verify_live(android_pid, *, wine_pid=None, adb=None):
    if type(android_pid) is not int or android_pid < 1:
        raise ValueError("Need a verified Android game PID")
    if adb is None:
        adb = ["adb"]
    identity = pico_boot.read_identity(adb, android_pid)
    if wine_pid is None:
        result = subprocess.check_output(
            ["bash", str(fex.ROOT / "scripts/live-probe.sh"), "window"],
            text=True, timeout=25, stderr=subprocess.PIPE,
        )
        match = re.search(r"^gamePid=([1-9][0-9]*) ", result, re.MULTILINE)
        if not match:
            raise ValueError("Cannot identify the current Wine game process")
        wine_pid = int(match[1])
    # Wine's PE code can be anonymously mapped on Bionic. Both writable telemetry
    # files retain their names and establish which Android process uses them.
    pico_boot.shell(adb, _app_command(_PATHS + _BASELINE + _OWNED + f'''
test "$candidate" = {CANDIDATE_SHA256}
regular "$target" && test "$(digest "$target")" = "$candidate"
grep -Fq '/{COUNTERS}' /proc/{android_pid}/maps
grep -Fq '/{fex.PROFILE_FILE}' /proc/{android_pid}/maps
''' + "".join(f"tr '\\000' '\\n' < /proc/{android_pid}/environ | grep -Fxq {shlex.quote(f'{key}={value}')}\n"
             for key, value in ENV.items())))
    for _ in range(5):
        first, second = _live_reads(adb)
        try:
            observed = read_snapshot(first, expected_pid=wine_pid, confirmation=second)
        except ValueError:
            time.sleep(0.05)
            continue
        if observed["state"] != "live" or pico_boot.read_identity(adb, android_pid) != identity:
            break
        return
    raise ValueError("Staged JIT-origin counters did not verify for the live Direct game")


def restore(*, variant=None):
    paths, digest, _ = _deployment(variant)
    name = "jit-origin" if variant is None else variant.name
    peer = "" if variant is None else ' "$peer"'

    # The current DLL and the managed install marker must still belong to this trial.
    # Leave the shortcut alone if its current bytes are neither of our copies.
    fex.private(paths + _BASELINE + _OWNED + f'''
test "$candidate" = {digest}
current=$(digest "$target")
case "$current" in
    {fex.ORYON_10X_SHA256}) ;;
    {digest})
        tmp=$(mktemp "$target.origin.XXXXXXXX")
        trap 'rm -f "$tmp"' EXIT
        cp -p "$state/fex.before" "$tmp"
        test "$(digest "$tmp")" = {fex.ORYON_10X_SHA256}
        test "$(digest "$target")" = "$candidate"
        mv -f "$tmp" "$target"
        ;;
    *) exit 1 ;;
esac
if ! regular "$entry" || ! cmp -s "$entry" "$state/shortcut.before"; then
    regular "$entry"
    regular "$state/shortcut.launch"
    cmp -s "$entry" "$state/shortcut.launch"
    shortcut=$(mktemp "$entry.origin.XXXXXXXX")
    trap 'rm -f "$shortcut"' EXIT
    cp -p "$state/shortcut.before" "$shortcut"
    cmp -s "$entry" "$state/shortcut.launch"
    mv -f "$shortcut" "$entry"
fi
# Preserve owned unarchived bytes even if the game failed to finalize them.
detached=
for counters in "$file"{peer}; do
    if test -e "$counters" || test -L "$counters"; then
        regular "$state/shortcut.launch"
        regular "$counters"
        if test -z "$detached"; then detached=$(mktemp -d {fex.SAVE}/{name}-unarchived.XXXXXXXX); fi
        if test "$counters" = "$file"; then
            mv "$counters" "$detached/counters.bin"
        else
            mv "$counters" "$detached/peer.bin"
        fi
    fi
done
if regular "$state/shortcut.launch"; then rm "$state/shortcut.launch"; fi
rm "$state/fex.before" "$state/shortcut.before" "$state/candidate.sha256"
rmdir "$state"
''')


def read_snapshot(data, *, expected_pid, confirmation=None):
    if __package__:
        from .jit_origin import read_snapshot as decode
    else:
        from jit_origin import read_snapshot as decode
    return decode(data, expected_pid=expected_pid, confirmation=confirmation)


def _validated_file():
    return _PATHS + _OWNED + f'''
test "$candidate" = {CANDIDATE_SHA256}
regular "$target" && test "$(digest "$target")" = "$candidate"
regular "$file" && test "$(wc -c < "$file")" -eq {FILE_BYTES}
'''


def _app_command(command):
    # vr.HOME validates the active isolated prefix and changes its working dir.
    # The managed FEX and capture paths are relative to the app's data directory.
    return shlex.join(["run-as", fex.APP, "sh", "-ec",
                       'app_root=$PWD\n' + vr.HOME + 'cd "$app_root"\n' + command])


def _live_reads(adb):
    raw = pico_boot.shell(adb, _app_command(_validated_file() + 'cat "$file"; cat "$file"'))
    if len(raw) != 2 * FILE_BYTES:
        raise ValueError("Incomplete JIT origin counter pair")
    return raw[:FILE_BYTES], raw[FILE_BYTES:]


def publish(output, raw, metadata):
    if not output.parent.resolve().is_relative_to(fex.ROOT / "build") or output.suffix != ".bin":
        raise ValueError("Choose a fresh .bin output in the local build directory")
    sidecar = output.with_suffix(".json")
    if any(path.exists() or path.is_symlink() for path in (output, sidecar)):
        raise FileExistsError("Choose a fresh JIT origin capture path")
    with tempfile.TemporaryDirectory(dir=output.parent) as name:
        tmp = Path(name)
        blob, info = tmp / "payload", tmp / "sidecar"
        blob.write_bytes(raw)
        info.write_text(json.dumps({**metadata, "sha256": fex.sha(raw)}, indent=2) + "\n")
        os.link(info, sidecar)
        try:
            os.link(blob, output)
        except OSError:
            if not sidecar.is_symlink() and sidecar.exists() and sidecar.samefile(info):
                sidecar.unlink()
            raise


def _boot_identity(adb, boot):
    identity = pico_boot.read_identity(adb, boot["pid"])
    seen = pico_boot.observe(identity, pico_boot.read_clock(adb))
    if any(seen[key] != boot.get(key) for key in BOOT_FIELDS):
        raise ValueError("JIT origin capture requires the current Direct boot identity")
    return identity


def capture(adb, boot, wine_pid, output):
    identity = _boot_identity(adb, boot)
    for _ in range(5):
        before = pico_boot.read_clock(adb)
        raw, confirmation = _live_reads(adb)
        after = pico_boot.read_clock(adb)
        try:
            decoded = read_snapshot(raw, expected_pid=wine_pid, confirmation=confirmation)
        except ValueError:
            time.sleep(0.05)
            continue
        if decoded["state"] != "live":
            raise ValueError("Game finalized during live JIT origin capture")
        if after.earliest_ns <= before.latest_ns or pico_boot.read_identity(adb, identity.pid) != identity:
            raise ValueError("Game or device clock changed during JIT origin capture")
        publish(output, raw, {**{key: boot[key] for key in BOOT_FIELDS}, "wine_pid": wine_pid,
                              "before": asdict(before), "after": asdict(after), "finalized": False,
                              "ticks_per_second": identity.ticks_per_second,
                              "stable_reads": 2, "fex_sha256": CANDIDATE_SHA256})
        return
    raise ValueError("No stable JIT origin counter snapshot")


def mark_exit(adb, boot, wine_pid, output):
    identity = _boot_identity(adb, boot)
    if not output.parent.resolve().is_relative_to(fex.ROOT / "build") or output.suffix != ".json":
        raise ValueError("Choose a fresh pre-close marker in the local build directory")
    observed = pico_boot.read_clock(adb)
    if pico_boot.read_identity(adb, identity.pid) != identity:
        raise ValueError("Game changed before the normal close request")
    record = {key: boot[key] for key in BOOT_FIELDS}
    record.update(wine_pid=wine_pid, ticks_per_second=identity.ticks_per_second,
                  fex_sha256=CANDIDATE_SHA256, before=asdict(observed))
    with output.open("x") as stream:
        json.dump(record, stream, indent=2)


def close_exit_code(proof, wine_pid):
    if proof is None:
        return None
    fields = re.fullmatch(r"close=requested\ngame-wine-pid=([1-9][0-9]{0,9})\ngame-exit=([0-9]{1,10}|unknown)\n?", proof)
    if not fields or int(fields[1]) != wine_pid:
        raise ValueError("Normal close evidence does not match this Wine process")
    if fields[2] == "unknown":
        return None
    code = int(fields[2])
    if code >= 2**32:
        raise ValueError("Invalid close exit code")
    return code


def archive(wine_pid, output, *, adb=None, boot=None, last_live=None, exit_mark=None, close_proof=None):
    if __package__:
        from . import fex_profile_device as profiles
    else:
        import fex_profile_device as profiles
    guard = _validated_file() + f'''
regular "$state/shortcut.launch"
grep -Eq '(^|[[:space:]])shutdown-complete=1($|[[:space:]])' {STEAM_LOG}
'''
    raw = fex.private(guard + '\ncat "$file"')
    if read_snapshot(raw, expected_pid=wine_pid)["state"] != "final":
        raise ValueError("Expected a finalized JIT origin record after Steam sync and Wine exit")
    legacy = fex.private(profiles.VERIFY + f'head -c {profiles.reader.FILE_BYTES} "$f"')
    profiles.decode(legacy, wine_pid, "oryon-10x")
    game_exit_code = close_exit_code(close_proof, wine_pid)
    metadata = {"wine_pid": wine_pid, "finalized": True, "fex_sha256": CANDIDATE_SHA256,
                "shutdown_complete": True, "game_exit_code": game_exit_code, "normal_exit": game_exit_code == 0}
    if boot is not None and last_live is not None:
        if (any(last_live.get(key) != boot[key] for key in BOOT_FIELDS)
                or last_live.get("fex_sha256") != CANDIDATE_SHA256 or last_live.get("wine_pid") != wine_pid
                or last_live.get("finalized") is not False or last_live.get("stable_reads") != 2
                or not re.fullmatch(r"[0-9a-f]{64}", last_live.get("sha256", ""))
                or type(last_live.get("ticks_per_second")) is not int or last_live["ticks_per_second"] < 1):
            raise ValueError("Last live JIT origin record does not belong to this boot")
        after = pico_boot.read_clock(adb)
        before = last_live["after"]
        if exit_mark:
            keys = (*BOOT_FIELDS, "fex_sha256", "wine_pid", "ticks_per_second")
            if any(exit_mark.get(key) != last_live[key] for key in keys):
                raise ValueError("Pre-close marker does not belong to this boot")
            before = exit_mark["before"]
            if before["earliest_ns"] < last_live["after"]["latest_ns"]:
                raise ValueError("Pre-close marker predates the last confirmed live capture")
            metadata["exit_mark"] = True
        if after.earliest_ns <= before["latest_ns"]:
            raise ValueError("Final capture clock does not follow the last live phase")
        metadata.update({key: boot[key] for key in BOOT_FIELDS}, before=before, after=asdict(after),
                        ticks_per_second=last_live["ticks_per_second"], last_live_sha256=last_live["sha256"])
    publish(output.with_suffix(".profile.bin"), legacy,
            {"wine_pid": wine_pid, "layout": "oryon-10x", "source": "jit-origin", "origin_sha256": fex.sha(raw)})
    publish(output, raw, metadata)
    fex.private(guard + f'''
test "$(digest "$file")" = {fex.sha(raw)}
rm "$file"
''')
    restore()
    if profiles.archive(wine_pid, "oryon-10x") != fex.sha(legacy):
        raise ValueError("Legacy profile changed during archival")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("stage").add_argument("candidate", type=Path)
    live = commands.add_parser("capture")
    live.add_argument("boot", type=Path)
    live.add_argument("wine_pid", type=int)
    live.add_argument("output", type=Path)
    exit_mark = commands.add_parser("exit-mark")
    exit_mark.add_argument("boot", type=Path)
    exit_mark.add_argument("wine_pid", type=int)
    exit_mark.add_argument("output", type=Path)
    final = commands.add_parser("archive")
    final.add_argument("wine_pid", type=int)
    final.add_argument("output", type=Path)
    final.add_argument("--boot", type=Path)
    final.add_argument("--last-live", type=Path, help="Sidecar JSON from this boot's last live capture")
    final.add_argument("--exit-mark", type=Path, help="Verified pre-close BOOTTIME marker")
    final.add_argument("--close-proof", type=Path, help="Same-PID close result from the controlled Win32 helper")
    commands.add_parser("restore")
    args = parser.parse_args(argv)
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial:
        parser.error("Set ANDROID_SERIAL to the verified target")
    os.umask(0o077)
    try:
        if args.action == "stage":
            stage(args.candidate)
        elif args.action == "capture":
            capture(["adb", "-s", serial], json.loads(args.boot.read_text()), args.wine_pid, args.output)
        elif args.action == "exit-mark":
            mark_exit(["adb", "-s", serial], json.loads(args.boot.read_text()), args.wine_pid, args.output)
        elif args.action == "archive":
            if bool(args.boot) != bool(args.last_live) or (args.exit_mark and not args.last_live):
                parser.error("--boot and --last-live must be supplied together; --exit-mark requires both")
            archive(args.wine_pid, args.output, adb=["adb", "-s", serial],
                    boot=json.loads(args.boot.read_text()) if args.boot else None,
                    last_live=json.loads(args.last_live.read_text()) if args.last_live else None,
                    exit_mark=json.loads(args.exit_mark.read_text()) if args.exit_mark else None,
                    close_proof=args.close_proof.read_text() if args.close_proof else None)
        else:
            restore()
    except subprocess.SubprocessError:
        parser.error("Device command failed an isolated-prefix, identity, or recovery check")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
