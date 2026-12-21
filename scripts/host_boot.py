#!/usr/bin/env python3
"""Read Linux MSFS startup timing without launching Steam or the game.

Use the reported observed_ns to bracket later events in the CLOCK_BOOTTIME
domain. --record creates a boot_compare.py input to fill in when the full
interactive main menu is observed. Existing records are preserved.
"""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
import time


GAME = b"flightsimulator2024.exe"
GAME_COMM = GAME[:15]
GAME_COMMS = (GAME_COMM, GAME, b"ace: winmain_z ")
PROC = Path("/proc")
SECOND_NS = 1_000_000_000
MANIFEST = "appmanifest_2537590.acf"
BUILD_ID = re.compile(rb'\s*"buildid"\s+"([1-9][0-9]{0,19})"\s*')


@dataclass(frozen=True)
class Process:
    pid: int
    start_ticks: int


def read_stat(pid_fd):
    fd = os.open("stat", os.O_RDONLY, dir_fd=pid_fd)
    with os.fdopen(fd, "rb") as stat_file:
        raw = stat_file.read(4096)
    name_begin = raw.find(b" (")
    name_end = raw.rfind(b") ")
    fields = raw[name_end + 2:].split()
    if name_begin < 0 or name_end <= name_begin or len(fields) < 20 or not fields[19].isdigit():
        return None
    return raw[name_begin + 2:name_end].lower(), fields[0], int(fields[19])


def has_game_argv0(pid_fd):
    # Only this field is needed to distinguish Wine's truncated comm from a
    # different executable with the same prefix. Do not read subsequent args.
    fd = os.open("cmdline", os.O_RDONLY, dir_fd=pid_fd)
    with os.fdopen(fd, "rb", buffering=0) as command:
        basename = bytearray()
        for _ in range(4096):
            byte = command.read(1)
            if byte == b"\0":
                return basename.lower() == GAME
            if byte == b"":
                break
            if byte in (b"/", b"\\"):
                basename.clear()
            else:
                basename.extend(byte)
    return False


def inspect_process(path, explicit=False):
    try:
        directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if os.fstat(directory).st_uid != os.geteuid():
                return None
            if not explicit:
                fd = os.open("comm", os.O_RDONLY, dir_fd=directory)
                with os.fdopen(fd, "rb") as comm_file:
                    if comm_file.read(64).removesuffix(b"\n").lower() not in GAME_COMMS:
                        return None
            before = read_stat(directory)
            if before is None:
                return None
            name, state, ticks = before
            if state in (b"Z", b"X", b"x") or (not explicit and name not in GAME_COMMS):
                return None
            if not has_game_argv0(directory):
                return None
            after = read_stat(directory)
            if after is None or after[0] != name or after[1] in (b"Z", b"X", b"x") or after[2] != ticks:
                return None
            return Process(int(path.name), ticks)
        finally:
            os.close(directory)
    except (FileNotFoundError, NotADirectoryError, ProcessLookupError, PermissionError):
        return None


def find_game(pid=None, proc=PROC):
    if pid is not None:
        return inspect_process(proc / str(pid), explicit=True)
    matches = [process for path in proc.iterdir() if path.name.isascii() and path.name.isdecimal()
               if (process := inspect_process(path)) is not None]
    if len(matches) > 1:
        pids = ", ".join(str(process.pid) for process in sorted(matches, key=lambda item: item.pid))
        raise ValueError(f"Multiple MSFS processes found ({pids}). Select one with --pid.")
    return matches[0] if matches else None


def observe(process, ticks_per_second, now_ns):
    if ticks_per_second <= 0 or SECOND_NS % ticks_per_second != 0:
        raise ValueError("Unsupported Linux process clock tick rate")
    ns_per_tick = SECOND_NS // ticks_per_second
    earliest = process.start_ticks * ns_per_tick
    if earliest > now_ns:
        raise ValueError("Process start is ahead of CLOCK_BOOTTIME")
    latest = min(now_ns, earliest + ns_per_tick - 1)
    return {
        "state": "running",
        "pid": process.pid,
        "clock": "CLOCK_BOOTTIME",
        "start_ticks": process.start_ticks,
        "ticks_per_second": ticks_per_second,
        "observed_ns": now_ns,
        "process_created": {"earliest_ns": earliest, "latest_ns": latest},
        "elapsed_since_creation": {"min_ns": now_ns - latest, "max_ns": now_ns - earliest},
    }


def installed_build(steamapps):
    try:
        with (steamapps / MANIFEST).open("rb") as manifest:
            for line in manifest:
                match = BUILD_ID.fullmatch(line)
                if match:
                    return match[1].decode("ascii")
    except FileNotFoundError:
        return None
    return None


def boot_record(status, cache_state):
    return {
        "schema_version": 1,
        "platform": "linux-steam-proton",
        "build_id": status["build_id"],
        "cache_state": cache_state,
        "clock": status["clock"],
        "process_created": status["process_created"],
        "menu_ready": None,
        "manual_waits": None,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pid", type=int, help="Inspect an explicitly selected Linux game PID")
    parser.add_argument("--steamapps", type=Path, default=Path.home() / ".steam/steam/steamapps",
                        help="Read the build ID from this Steam library's MSFS manifest")
    parser.add_argument("--no-build", action="store_true", help="Skip the Steam build lookup")
    parser.add_argument("--cache-state", choices=("cold", "warm", "unknown"), default="unknown")
    parser.add_argument("--record", type=Path, help="Create a new boot_compare.py input JSON")
    opts = parser.parse_args(argv)
    if opts.pid is not None and opts.pid < 1:
        parser.error("--pid must be positive")
    try:
        build = None if opts.no_build else installed_build(opts.steamapps)
        process = find_game(opts.pid)
        now_ns = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        if process is None:
            print(json.dumps({"state": "not-running", "clock": "CLOCK_BOOTTIME", "observed_ns": now_ns,
                              "build_id": build}, indent=2))
            return 1
        status = observe(process, os.sysconf("SC_CLK_TCK"), now_ns)
        status["build_id"] = build
        if opts.record is not None:
            record = json.dumps(boot_record(status, opts.cache_state), indent=2) + "\n"
            with opts.record.open("x", encoding="utf-8") as destination:
                destination.write(record)
        print(json.dumps(status, indent=2))
        return 0
    except ValueError as error:
        print(f"host_boot: {error}", file=sys.stderr)
    except OSError as error:
        print(f"host_boot: {error.strerror}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
