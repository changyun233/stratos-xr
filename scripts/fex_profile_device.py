#!/usr/bin/env python3
"""Export bounded FEX counters for the isolated PICO profile without game content."""
import argparse
from dataclasses import asdict
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import boot_compare, pico_boot, window_fex as fex
else:
    import boot_compare
    import pico_boot
    import window_fex as fex

spec = importlib.util.spec_from_file_location("window_profile_reader", fex.ROOT / "tools/probes/fex-profile-stats/read.py")
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)
VERIFY = f"""
f={fex.PROFILE_FILE}
test -f "$f" && test ! -L "$f" && test "$(stat -c %s "$f")" = {reader.FILE_BYTES} || exit 1
test "$(stat -c %u "$f")" = "$(id -u)" || exit 1
"""
# Protect slot membership with an epoch on the device. Individual counters
# from the same live thread can still advance between reads.
EXEC_MODES = ("private-exec", "oryon-10x", "oryon-vol", "oryon-recycle", "oryon-jit", "oryon-ir")
MODES = ("profile-stats", "profile-causes", *EXEC_MODES)


def snapshot_command(mode):
    if mode not in MODES:
        raise ValueError("Expected a private counter build")
    expected = {"profile-stats": fex.PROFILE_SHA256, "profile-causes": fex.CAUSES_SHA256,
                "private-exec": fex.EXEC_SHA256, "oryon-10x": fex.ORYON_10X_SHA256,
                "oryon-vol": fex.ORYON_VOL_SHA256,
                "oryon-recycle": fex.ORYON_RECYCLE_SHA256, "oryon-jit": fex.ORYON_JIT_SHA256,
                "oryon-ir": fex.ORYON_IR_SHA256}[mode]
    return fex.CHECK + f"""
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test ! -L {fex.TARGET} && test "$(sha256sum {fex.TARGET} | cut -c1-64)" = {expected} || exit 1
""" + VERIFY + f"""
stamp=$(stat -c '%d:%i' "$f")
epoch() {{ dd if="$f" bs=8 skip={reader.EPOCH_OFFSET // 8} count=1 2>/dev/null; }}
epoch
head -c {reader.FILE_BYTES} "$f"
epoch
test "$(stat -c '%d:%i' "$f")" = "$stamp"
"""


def decode(raw, wine_pid, mode):
    parsed = reader.decode(raw, wine_pid)
    if mode not in MODES or ("causes" in parsed) != (mode != "profile-stats"):
        raise ValueError("Profile extension does not match selected DLL")
    if ("exec_pages" in parsed) != (mode in EXEC_MODES):
        raise ValueError("Private cache extension does not match selected DLL")
    if (raw[1024:1032] == b"STFXJIT1") != (mode in ("oryon-jit", "oryon-ir")):
        raise ValueError("JIT range log does not match selected DLL")
    return parsed


def snapshot(adb, wine_pid, mode="profile-stats"):
    command = snapshot_command(mode)
    for _ in range(5):
        data = pico_boot.shell(adb, shlex.join(["run-as", fex.APP, "sh", "-ec", command]))
        raw = data[8:-8]
        offset = reader.EPOCH_OFFSET
        if len(raw) != reader.FILE_BYTES:
            raise ValueError("Truncated profile snapshot")
        if data[:8] == data[-8:] == raw[offset:offset+8] and not data[0] & 1:
            return raw, decode(raw, wine_pid, mode)
        time.sleep(0.05)
    raise RuntimeError("Thread registration changed during sampling")


def archive(wine_pid, mode="profile-stats", ir_output=None):
    # private() requires an idle prefix. Keep all old results in the backup folder.
    if mode not in MODES:
        raise ValueError("Expected a private counter build")
    fex.check_build(mode)
    old = fex.private(VERIFY + 'head -c 65536 "$f"')
    decode(old, wine_pid, mode)
    if mode == "oryon-ir":
        if ir_output is None:
            raise ValueError("Specify --ir-output for the IR map")
        if __package__:
            from . import boot_ir
        else:
            import boot_ir
        boot_ir.export(ir_output, wine_pid, old)
    digest = fex.sha(old)
    fex.private(VERIFY + f"""
test -d {fex.SAVE} && test ! -L {fex.SAVE} || exit 1
test "$(sha256sum "$f" | cut -c1-64)" = {digest}
dst=$(mktemp -d {fex.SAVE}/profile.XXXXXX)
mv -n "$f" "$dst/counters.bin"
test "$(sha256sum "$dst/counters.bin" | cut -c1-64)" = {digest}
""")
    return digest


def capture(adb, boot, wine_pid, output, mode="profile-stats"):
    boot_compare.read_run(boot, boot_compare.PICO)
    sidecar = output.with_suffix(".json")
    if output.suffix != ".bin" or any(path.exists() or path.is_symlink() for path in (output, sidecar)):
        raise ValueError("Choose a new .bin destination")
    if type(boot.get("pid")) is not int or type(boot.get("start_ticks")) is not int:
        raise ValueError("Need a verified PICO run")
    initial = pico_boot.read_identity(adb, boot["pid"])
    before = pico_boot.read_clock(adb)
    status = pico_boot.observe(initial, before)
    if any(status[k] != boot.get(k) for k in ("pid", "start_ticks", "build_id", "clock", "process_created")):
        raise ValueError("Mismatched game launch")
    raw, decoded = snapshot(adb, wine_pid, mode)
    after = pico_boot.read_clock(adb)
    if after.earliest_ns <= before.latest_ns or initial != pico_boot.read_identity(adb, initial.pid):
        raise ValueError("Game process or clock changed")
    meta = {k: boot[k] for k in ("schema_version", "clock", "pid", "start_ticks", "build_id")}
    meta.update(before=asdict(before), after=asdict(after), wine_pid=wine_pid, sha256=fex.sha(raw))
    # Stage privately on the same filesystem. The binary is published last
    # so a glob of snapshots only discovers fully written pairs.
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        payload, info = Path(tmp) / "data", Path(tmp) / "info"
        payload.write_bytes(raw)
        info.write_text(json.dumps(meta, indent=2) + "\n", encoding="ascii")
        os.link(info, sidecar)
        try:
            os.link(payload, output)
        except OSError:
            if not sidecar.is_symlink() and sidecar.exists() and sidecar.samefile(info):
                sidecar.unlink()
            raise
    result = {k: decoded[k] for k in ("pid", "counter_hz", "started", "retired", "live", "dropped", "totals")}
    if "causes" in decoded:
        result["causes"] = decoded["causes"]
    if "exec_pages" in decoded:
        result["exec_pages"] = decoded["exec_pages"]
    return result


def memory_sample(adb, identity):
    """Read process PSS and swap separately. Never attribute all of it to FEX."""
    command = shlex.join(["run-as", fex.APP, "cat", f"/proc/{identity.pid}/smaps_rollup"])
    raw = pico_boot.shell(adb, command)
    if pico_boot.read_identity(adb, identity.pid) != identity:
        raise ValueError("Game changed during memory sample")
    fields = {}
    for line in raw.splitlines():
        key, _, value = line.partition(b":")
        if key not in (b"Pss", b"SwapPss"):
            continue
        parts = value.split()
        if key in fields or len(parts) != 2 or not parts[0].isdigit() or parts[1] != b"kB":
            raise ValueError("Invalid smaps rollup")
        fields[key] = int(parts[0])
    if len(fields) != 2:
        raise ValueError("Incomplete smaps rollup")
    return fields[b"Pss"], fields[b"SwapPss"]


def watch(adb, boot, wine_pid, output, mode, count, interval):
    """Keep original counter exports and stream one memory observation per export."""
    if mode not in EXEC_MODES or not 1 <= count <= 600 or not 2 <= interval <= 120:
        raise ValueError("Expected an execution profile, 1–600 samples and a 2–120 second interval")
    identity = pico_boot.read_identity(adb, boot["pid"])
    if identity.start_ticks != boot["start_ticks"]:
        raise ValueError("Stale game identity")
    output.mkdir(mode=0o700)
    print("index age_s pss_kib swap_pss_kib ir_success guest_instructions code_bytes "
          "full_flush other_flush partial dropped", flush=True)
    for index in range(count):
        if index:
            time.sleep(interval)
        path = output / f"sample{index:03}.bin"
        result = capture(adb, boot, wine_pid, path, mode)
        pss, swap = memory_sample(adb, identity)
        before = json.loads(path.with_suffix(".json").read_text())["before"]
        age = before["earliest_ns"] / 1e9 - identity.start_ticks / identity.ticks_per_second
        causes = result["causes"]
        print(index, f"{age:.2f}", pss, swap, causes["ir_success"], causes["guest_instructions"],
              causes["code_bytes"], causes["full_flush"], causes["other_flush"],
              result["exec_pages"]["partial"], result["dropped"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wine-pid", type=int, required=True)
    parser.add_argument("--mode", choices=MODES, default=MODES[0])
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("archive").add_argument("--ir-output", type=Path)
    save = sub.add_parser("capture")
    save.add_argument("boot", type=Path)
    save.add_argument("output", type=Path)
    stream = sub.add_parser("watch")
    stream.add_argument("boot", type=Path)
    stream.add_argument("output", type=Path)
    stream.add_argument("--count", type=int, default=30)
    stream.add_argument("--interval", type=int, default=12)
    args = parser.parse_args()
    if not os.environ.get("ANDROID_SERIAL") or not 0 < args.wine_pid < 2**32:
        parser.error("Select ANDROID_SERIAL and a valid Windows PID")
    os.umask(0o077)
    try:
        if args.action == "watch":
            watch(["adb"], boot_compare.load_json(args.boot), args.wine_pid, args.output, args.mode,
                  args.count, args.interval)
        elif args.action == "capture":
            print(json.dumps(capture(["adb"], boot_compare.load_json(args.boot), args.wine_pid, args.output, args.mode)))
        else:
            print("Archived verified profile", archive(args.wine_pid, args.mode, args.ir_output))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"Profile operation failed: {exc}")


if __name__ == "__main__":
    main()
