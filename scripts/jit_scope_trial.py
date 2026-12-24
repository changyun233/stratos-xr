"""Manage the opt-in ARM64EC CompileBlock scope diagnostic in isolated xuser-4."""

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import subprocess
import time

if __package__:
    from . import fex_profile_device as profiles, jit_origin_trial as trial, pico_boot
    from .jit_origin import read_snapshot
    from .jit_scope import read_scope
else:
    import fex_profile_device as profiles
    import jit_origin_trial as trial
    import pico_boot
    from jit_origin import read_snapshot
    from jit_scope import read_scope


fex = trial.fex
SCOPE = fex.BASE + "/window-jit-scope-v1.bin"
PIN = "9af18ba17b1a926a6f2cfadfc87f604b1446324c942f6f8171a1f5d24906ce03"
ENV = {**trial.ENV, "STRATOS_FEX_JIT_SCOPE": "1", "STRATOS_FEX_JIT_SCOPE_SAMPLE": "64"}
DEPLOYMENT = trial.Deployment("jit-scope", PIN, SCOPE, trial.COUNTERS,
                              (trial.OPT_IN, "STRATOS_FEX_JIT_SCOPE", "STRATOS_FEX_JIT_SCOPE_SAMPLE"))

_VALIDATE = DEPLOYMENT.paths + trial._BASELINE + trial._OWNED + f'''
test "$candidate" = {PIN}
test "$(digest "$target")" = "$candidate"
for path in "$file" "$peer"; do
    regular "$path"
    test "$(wc -c < "$path")" -eq {trial.FILE_BYTES}
done
''' + profiles.VERIFY

_LEGACY_READ = f'''
dd if="$f" bs=8 skip={profiles.reader.EPOCH_OFFSET // 8} count=1 2>/dev/null
cat "$f"
dd if="$f" bs=8 skip={profiles.reader.EPOCH_OFFSET // 8} count=1 2>/dev/null
'''
_LIVE_READ = _VALIDATE + 'cat "$file"; cat "$file"; cat "$peer"; cat "$peer"\n' + _LEGACY_READ


def require_staged():
    trial.require_staged(variant=DEPLOYMENT)


def publish_shortcut(data):
    trial.publish_shortcut(data, variant=DEPLOYMENT)


def restore():
    trial.restore(variant=DEPLOYMENT)


def _records(data, wine_pid, *, final):
    pages = 2 if final else 4
    legacy_size = profiles.reader.FILE_BYTES + (0 if final else 16)
    size = trial.FILE_BYTES
    if len(data) != pages * size + legacy_size:
        raise ValueError("Incomplete JIT-scope, origin, or legacy counter bundle")
    scope = data[:size]
    origin = data[size:2 * size] if final else data[2 * size:3 * size]
    scope_confirm = None if final else data[size:2 * size]
    origin_confirm = None if final else data[3 * size:4 * size]
    legacy = data[pages * size:]
    if not final:
        begin, legacy, end = legacy[:8], legacy[8:-8], legacy[-8:]
        offset = profiles.reader.EPOCH_OFFSET
        if begin != end or begin != legacy[offset:offset + 8] or begin[0] & 1:
            raise ValueError("Legacy thread slot registration changed")
    scope_record = read_scope(scope, expected_pid=wine_pid, confirmation=scope_confirm)
    origin_record = read_snapshot(origin, expected_pid=wine_pid, confirmation=origin_confirm)
    legacy_record = profiles.decode(legacy, wine_pid, "oryon-10x")
    expected_state = "final" if final else "live"
    if (scope_record["state"] != expected_state or origin_record["state"] != expected_state
            or scope_record["sample_period"] != 64
            or scope_record["frequency_hz"] != origin_record["frequency_hz"]
            or scope_record["frequency_hz"] != legacy_record["counter_hz"]):
        raise ValueError("Counter state, sampling period, or clock does not match")
    return scope, origin, legacy


def _verify_process(adb, identity):
    pid = identity.pid
    maps = "".join(f"grep -Fq '/{path}' /proc/{pid}/maps\n"
                   for path in (SCOPE, trial.COUNTERS, fex.PROFILE_FILE))
    variables = "".join(f"tr '\\000' '\\n' < /proc/{pid}/environ | grep -Fxq '{key}={value}'\n"
                        for key, value in ENV.items())
    pico_boot.shell(adb, trial._app_command(_VALIDATE + maps + variables))


def _capture_live(adb, identity, wine_pid):
    for _ in range(5):
        before = pico_boot.read_clock(adb)
        data = pico_boot.shell(adb, trial._app_command(_LIVE_READ))
        after = pico_boot.read_clock(adb)
        try:
            counters = _records(data, wine_pid, final=False)
        except ValueError:
            time.sleep(0.05)
            continue
        if before.latest_ns >= after.earliest_ns or pico_boot.read_identity(adb, identity.pid) != identity:
            raise ValueError("Game or clock changed during scoped capture")
        return counters, before, after
    raise ValueError("No stable same-process JIT scope counter bundle")


def verify_live(android_pid, *, adb=None, wine_pid=None):
    adb = ["adb"] if adb is None else adb
    identity = pico_boot.read_identity(adb, android_pid)
    if wine_pid is None:
        result = subprocess.check_output(
            ["bash", str(fex.ROOT / "scripts/live-probe.sh"), "window"],
            text=True, timeout=25, stderr=subprocess.PIPE,
        )
        match = re.search(r"^gamePid=([1-9][0-9]*) ", result, re.MULTILINE)
        if not match:
            raise ValueError("Cannot identify the Wine game process")
        wine_pid = int(match[1])
    _verify_process(adb, identity)
    _capture_live(adb, identity, wine_pid)


def _publish(output, counters, metadata):
    scope, origin, legacy = counters
    paths = (output, output.with_suffix(".origin.bin"), output.with_suffix(".profile.bin"))
    for path in paths:
        if any(item.exists() or item.is_symlink() for item in (path, path.with_suffix(".json"))):
            raise FileExistsError("Choose a fresh JIT scope output family")
    for path, raw in zip(paths, counters, strict=True):
        trial.publish(path, raw, {**metadata, "scope_sha256": fex.sha(scope),
                                 "origin_sha256": fex.sha(origin), "legacy_sha256": fex.sha(legacy)})


def capture(adb, boot, wine_pid, output):
    identity = trial._boot_identity(adb, boot)
    _verify_process(adb, identity)
    counters, before, after = _capture_live(adb, identity, wine_pid)
    _publish(output, counters, {
        **{key: boot[key] for key in trial.BOOT_FIELDS},
        "wine_pid": wine_pid, "ticks_per_second": identity.ticks_per_second, "fex_sha256": PIN,
        "before": asdict(before), "after": asdict(after), "finalized": False, "stable_reads": 2,
        "legacy_epoch_stable": True,
    })


def archive(adb, boot, previous, wine_pid, proof, output):
    if (trial.close_exit_code(proof, wine_pid) != 0
            or any(previous.get(key) != boot[key] for key in trial.BOOT_FIELDS)
            or previous.get("wine_pid") != wine_pid or previous.get("fex_sha256") != PIN
            or previous.get("finalized") is not False or previous.get("stable_reads") != 2
            or previous.get("legacy_epoch_stable") is not True
            or not re.fullmatch(r"[a-f0-9]{64}", previous.get("sha256", ""))
            or previous.get("scope_sha256") != previous["sha256"]):
        raise ValueError("Expected the same game's normal close and a confirmed last live bundle")
    guard = _VALIDATE + f'''
regular "$state/shortcut.launch"
grep -Eq '(^|[[:space:]])shutdown-complete=1($|[[:space:]])' {trial.STEAM_LOG}
'''
    counters = _records(fex.private(guard + 'cat "$file"; cat "$peer"; cat "$f"'), wine_pid, final=True)
    after = pico_boot.read_clock(adb)
    if previous["after"]["latest_ns"] >= after.earliest_ns:
        raise ValueError("Archive clock does not follow the last confirmed live capture")
    _publish(output, counters, {
        **{key: boot[key] for key in trial.BOOT_FIELDS}, "wine_pid": wine_pid, "fex_sha256": PIN,
        "finalized": True, "game_exit_code": 0, "shutdown_complete": True,
        "before": previous["after"], "after": asdict(after), "last_live_sha256": previous["sha256"],
    })
    fex.private(guard + f'''
test "$(digest "$file")" = {fex.sha(counters[0])}
test "$(digest "$peer")" = {fex.sha(counters[1])}
rm "$file" "$peer"
''')
    restore()
    if profiles.archive(wine_pid, "oryon-10x") != fex.sha(counters[2]):
        raise ValueError("Legacy profile changed during archival")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("stage").add_argument("candidate", type=Path)
    commands.add_parser("restore")
    live = commands.add_parser("capture")
    final = commands.add_parser("archive")
    for command in (live, final):
        command.add_argument("boot", type=Path)
        command.add_argument("wine_pid", type=int)
        command.add_argument("output", type=Path)
    final.add_argument("--last-live", type=Path, required=True)
    final.add_argument("--close-proof", type=Path, required=True)
    args = parser.parse_args(argv)
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial:
        parser.error("Set ANDROID_SERIAL to the verified target")
    os.umask(0o077)
    adb = ["adb", "-s", serial]
    try:
        if args.action == "stage":
            trial.stage(args.candidate, variant=DEPLOYMENT)
        elif args.action == "restore":
            restore()
        else:
            boot = json.loads(args.boot.read_text())
            if args.action == "capture":
                capture(adb, boot, args.wine_pid, args.output)
            else:
                archive(adb, boot, json.loads(args.last_live.read_text()), args.wine_pid,
                        args.close_proof.read_text(), args.output)
    except subprocess.SubprocessError:
        parser.error("Device command failed an isolated-prefix, identity, or recovery check")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
