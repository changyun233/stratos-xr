#!/usr/bin/env python3
"""Read the isolated PICO game's boot time and make local observation marks.

For a screenshot or input event, take a --clock sample before and after it.
Use the first sample's observed.earliest_ns and the second sample's
observed.latest_ns for the event bounds. Use --record to create a new
boot_compare.py input and fill in menu_ready once the full interactive main
menu has been observed.
"""

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

if __package__:
    from .boot_compare import Bounds, PICO
    from .window_pages import APP, DRIVE, HOME
else:
    from boot_compare import Bounds, PICO
    from window_pages import APP, DRIVE, HOME


SECOND_NS = 1_000_000_000
UPTIME_STEP_NS = 10_000_000
UPTIME = re.compile(rb"([0-9]{1,19})[.]([0-9]{2})\s+[0-9]{1,19}[.][0-9]{2}\s*")
BUILD_ID = re.compile(r"[1-9][0-9]{0,19}")
MAX_U64 = (1 << 64) - 1
MARKER = f"{DRIVE}/stratos-xr/MSFS2024.build"


@dataclass(frozen=True)
class Identity:
    pid: int
    start_ticks: int
    ticks_per_second: int
    build_id: str


def shell(adb, command):
    return subprocess.check_output(adb + ["shell", "-T", command], stderr=subprocess.PIPE, timeout=20)


def parse_uptime(raw):
    match = UPTIME.fullmatch(raw)
    if match is None:
        raise ValueError("Unexpected Android /proc/uptime format")
    earliest = int(match[1]) * SECOND_NS + int(match[2]) * UPTIME_STEP_NS
    latest = earliest + UPTIME_STEP_NS - 1
    if latest > MAX_U64:
        raise ValueError("Android uptime is out of range")
    return Bounds(earliest, latest)


def read_clock(adb):
    # Android exposes /proc/uptime to adb shell, not to the app UID.
    return parse_uptime(shell(adb, "cat /proc/uptime"))


def read_identity(adb, pid=None):
    if pid is not None and (type(pid) is not int or pid < 1):
        raise ValueError("Expected a positive Android game PID")
    requested = "" if pid is None else str(pid)
    command = fr"""
test -d {HOME} && test ! -L {HOME} || exit 1
test "$(readlink files/imagefs/home/xuser)" = ./xuser-4
test -f {HOME}/.stratos-ui-test && test ! -L {HOME}/.stratos-ui-test || exit 1
test ! -L {DRIVE}/stratos-xr
test -f {MARKER} && test ! -L {MARKER} || exit 1
names=$(ps -A -o PID,NAME)
matches=$(printf '%s\n' "$names" | awk -v wanted='{requested}' '
    $1 ~ /^[0-9]+$/ && (wanted == "" || $1 == wanted) {{
        path = $0
        sub(/^[[:space:]]*[0-9]+[[:space:]]+/, "", path)
        gsub(/\\/, "/", path)
        if (tolower(path) ~ /(^|\/)msfs2024\/flightsimulator2024[.]exe$/) print $1
    }}')
set -- $matches
test "$#" -eq 1
pid=$1
uid=$(id -u)
test "$(awk '$1 == "Uid:" {{ print $2, $3; exit }}' "/proc/$pid/status")" = "$uid $uid"
ticks=$(sed 's/^.*) //' "/proc/$pid/stat" | awk '$1 !~ /^[ZXx]$/ && $20 ~ /^[0-9]+$/ {{print $20}}')
test -n "$ticks"
hz=$(getconf CLK_TCK)
printf '%s %s %s\n' "$pid" "$ticks" "$hz"
cat {MARKER}
"""
    raw = shell(adb, shlex.join(["run-as", APP, "sh", "-ec", command]))
    lines = raw.decode("ascii").splitlines()
    if len(lines) != 2:
        raise ValueError("Expected game process fields and the MSFS build marker")
    fields = lines[0].split()
    marker = lines[1].split()
    if len(fields) != 3 or any(not re.fullmatch(r"[0-9]{1,20}", field) for field in fields):
        raise ValueError("Could not verify the PICO game process start tick")
    if (len(marker) != 4 or marker[0] != "2537590" or not BUILD_ID.fullmatch(marker[1])
            or any(not re.fullmatch(r"[1-9][0-9]{0,19}", field) for field in marker[2:])):
        raise ValueError("Unexpected MSFS2024.build marker in xuser-4")
    found, ticks, hz = map(int, fields)
    if not 0 < found <= MAX_U64 or ticks > MAX_U64 or (pid is not None and found != pid):
        raise ValueError("Unexpected PICO game process identity")
    return Identity(found, ticks, hz, marker[1])


def observe(identity, now):
    hz = identity.ticks_per_second
    if hz <= 0 or SECOND_NS % hz != 0:
        raise ValueError("Unsupported PICO process clock tick rate")
    period = SECOND_NS // hz
    earliest = identity.start_ticks * period
    if earliest > now.latest_ns:
        raise ValueError("PICO process start is ahead of Android uptime")
    created = Bounds(earliest, min(now.latest_ns, earliest + period - 1))
    elapsed = now.since(created)
    return {
        "state": "running",
        "clock": "CLOCK_BOOTTIME",
        **asdict(identity),
        "observed": asdict(now),
        "process_created": asdict(created),
        "elapsed_since_creation": {"min_ns": elapsed.earliest_ns, "max_ns": elapsed.latest_ns},
    }


def sample(adb, pid=None, expected_ticks=None, expected_build=None):
    initial = read_identity(adb, pid)
    if expected_ticks is not None and initial.start_ticks != expected_ticks:
        raise ValueError("PICO game launch changed")
    if expected_build is not None and initial.build_id != expected_build:
        raise ValueError("PICO game build does not match --expect-build")
    now = read_clock(adb)
    if read_identity(adb, pid) != initial:
        raise ValueError("PICO game process or build changed during clock sampling")
    return observe(initial, now)


def boot_record(status, cache_state):
    return {
        "schema_version": 1,
        "platform": PICO,
        "build_id": status["build_id"],
        "cache_state": cache_state,
        "clock": status["clock"],
        "pid": status["pid"],
        "start_ticks": status["start_ticks"],
        "process_created": status["process_created"],
        "menu_ready": None,
        "manual_waits": None,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--serial", help="ADB device serial (defaults to normal adb selection and ANDROID_SERIAL)")
    parser.add_argument("--clock", action="store_true", help="Read only Android uptime, in one shell call")
    parser.add_argument("--pid", type=int, help="Require this Android game PID")
    parser.add_argument("--expect-start-ticks", type=int, help="Require the same launch as a previous status")
    parser.add_argument("--expect-build", help="Require this Steam build number in the xuser-4 marker")
    parser.add_argument("--cache-state", choices=("cold", "warm", "unknown"), default="unknown")
    parser.add_argument("--record", type=Path, help="Create a new boot_compare.py input JSON")
    opts = parser.parse_args(argv)
    if opts.pid is not None and opts.pid < 1:
        parser.error("--pid must be positive")
    if opts.expect_start_ticks is not None and not 0 <= opts.expect_start_ticks <= MAX_U64:
        parser.error("--expect-start-ticks must be an unsigned 64-bit integer")
    if opts.expect_start_ticks is not None and opts.pid is None:
        parser.error("--expect-start-ticks requires --pid")
    if opts.expect_build is not None and not BUILD_ID.fullmatch(opts.expect_build):
        parser.error("--expect-build must be a Steam build number")
    if opts.clock and any(value is not None for value in (opts.pid, opts.expect_start_ticks, opts.expect_build, opts.record)):
        parser.error("--clock only samples uptime")
    serial = opts.serial or os.environ.get("ANDROID_SERIAL")
    adb = ["adb", "-s", serial] if serial else ["adb"]
    try:
        if opts.clock:
            print(json.dumps({"clock": "CLOCK_BOOTTIME", "observed": asdict(read_clock(adb))}, indent=2))
            return 0
        if serial is None:
            found = subprocess.check_output(["adb", "get-serialno"], stderr=subprocess.PIPE, timeout=20).decode().strip()
            if not found or found == "unknown" or any(char.isspace() for char in found):
                raise ValueError("Could not identify one PICO device")
            adb = ["adb", "-s", found]
        status = sample(adb, opts.pid, opts.expect_start_ticks, opts.expect_build)
        if opts.record is not None:
            record = json.dumps(boot_record(status, opts.cache_state), indent=2) + "\n"
            with opts.record.open("x", encoding="utf-8") as destination:
                destination.write(record)
        print(json.dumps(status, indent=2))
        return 0
    except ValueError as error:
        print(f"pico_boot: {error}", file=sys.stderr)
    except OSError as error:
        print(f"pico_boot: {error.strerror}", file=sys.stderr)
    except subprocess.SubprocessError:
        print("pico_boot: ADB could not verify the xuser-4 game process, build, or clock", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
