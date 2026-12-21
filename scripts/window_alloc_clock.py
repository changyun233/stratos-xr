#!/usr/bin/env python3
"""Bracket a fresh clock request on PICO, then bind a private allocation export."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import time

if __package__:
    from . import window_alloc_report as report
    from .window_fex import APP, BASE, ROOT
else:
    import window_alloc_report as report
    from window_fex import APP, BASE, ROOT


def uptime(text):
    if not re.fullmatch(r"[0-9]{1,12}\.[0-9]{2}", text):
        raise ValueError("invalid shell uptime")
    return int(text.replace(".", "")) * 10_000_000


def parse(lines, boot):
    created = report.pressure.read_creation(json.dumps(boot))
    stamps = []
    identity = None
    previous = -1
    for line in lines:
        pid, ticks, filename, token, before, stamp, after = line.split()
        if (pid != str(boot["pid"]) or ticks != str(boot["start_ticks"])
                or not report.ALLOC_NAME.fullmatch(filename)
                or not re.fullmatch(r"clock-[0-9a-f]{16}:[0-9]+:[0-9]+:[0-9]+", token)
                or not re.fullmatch(r"[0-9]{1,20}", stamp)):
            raise ValueError("unexpected clock stream or game identity")
        stream, seq = token.rsplit(":", 1)
        if identity is None:
            identity = filename, stream
        if identity != (filename, stream) or int(seq) <= previous:
            raise ValueError("changed clock stream or repeated reply")
        previous = int(seq)
        lo, hi = uptime(before), uptime(after) + 9_999_999
        if (lo < created.latest_ns or hi < lo or not 0 < int(stamp) <= 2**64 - 1
                or (stamps and (lo <= stamps[-1]["boottime"]["latest_ns"] or int(stamp) <= stamps[-1]["qpc_ns"]))):
            raise ValueError("invalid clock order")
        stamps.append({"qpc_ns": int(stamp), "boottime": {"earliest_ns": lo, "latest_ns": hi}})
    if not stamps:
        raise ValueError("empty clock stream")
    return identity, stamps


def capture(args, boot):
    if not report.ALLOC_NAME.fullmatch(args.filename) or not 1 <= args.samples <= 120 or not 2 <= args.interval <= 90:
        raise ValueError("expected allocation filename and bounded sample count/interval")
    report.pressure.read_creation(json.dumps(boot))
    for field in ("pid", "start_ticks"):
        if type(boot.get(field)) is not int or boot[field] <= 0:
            raise ValueError("invalid process identifier")
    command = ["adb", "shell", "-T", "sh", "-s", str(boot["pid"]), str(boot["start_ticks"]), args.filename]
    script = (ROOT / "tools/android/alloc-clock.sh").read_bytes()
    rows = []
    with args.log.open("x", encoding="ascii") as out:
        for i in range(args.samples):
            if i:
                time.sleep(args.interval)
            line = subprocess.check_output(command, input=script, timeout=18).decode("ascii").strip()
            rows.append(line)
            parse(rows, boot)
            print(line, file=out, flush=True)
            print(line, flush=True)


def export(args, boot):
    (name, identity), stamps = parse(args.log.read_text("ascii").splitlines(), boot)
    if len(stamps) < 2:
        raise ValueError("need at least two clock observations")
    token = identity.split(":", 1)[1]
    script = f"""
set -eu
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test -f files/imagefs/home/xuser-4/.stratos-ui-test
cd {BASE}
test -f {name} && test ! -L {name}
exec 3<{name}
test "$(stat -Lc %d:%i /proc/$$/fd/3)" = {token}
cat <&3
"""
    contents = subprocess.check_output(["adb", "shell", "-T", "run-as", APP, "sh", "-es"],
                                       input=script.encode("ascii"), timeout=25)
    report.allocation_rows(contents.decode("ascii"))
    pressure = report.budget.snapshot(args.pressure_log, allow_append=True).encode("ascii")
    report.pressure.read_pressure(pressure.decode("ascii"))
    record = {"schema_version": 1, "pid": boot["pid"], "start_ticks": boot["start_ticks"],
              "alloc_file": name, "alloc_clock": report.QPC, "pressure_clock": report.BOOTTIME,
              "alloc_sha256": sha256(contents).hexdigest(), "pressure_sha256": sha256(pressure).hexdigest(),
              "anchors": stamps}
    args.directory.mkdir(mode=0o700, exist_ok=False)
    (args.directory / name).write_bytes(contents)
    (args.directory / "pressure.log").write_bytes(pressure)
    (args.directory / "anchors.json").write_text(json.dumps(record, indent=2) + "\n", encoding="ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot_record", type=Path)
    parser.add_argument("log", type=Path)
    commands = parser.add_subparsers(required=True)
    live = commands.add_parser("capture")
    live.add_argument("filename")
    live.add_argument("--samples", type=int, default=18)
    live.add_argument("--interval", type=int, default=30)
    live.set_defaults(func=capture)
    save = commands.add_parser("export")
    save.add_argument("pressure_log", type=Path)
    save.add_argument("directory", type=Path)
    save.set_defaults(func=export)
    args = parser.parse_args()
    try:
        args.func(args, report.boot.load_json(args.boot_record))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
