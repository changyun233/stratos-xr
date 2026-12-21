#!/usr/bin/env python3
"""Compare the last complete MSFS VFS command list on Proton and on PICO."""
import argparse
from pathlib import Path
import re
import shlex
import subprocess
import sys

TITLE = "Microsoft Flight Simulator 2024"
FIELDS = ("main execution", "system updates", "notification broadcast", "in total")
TIMING = re.compile(r"Command list '([^']+)' (main execution|system updates|notification broadcast|in total)"
                    r" took\s+([0-9]+\.[0-9]+)\s+seconds")


def last_complete(text):
    pending = {}
    last = None
    for key, kind, seconds in TIMING.findall(text):
        if kind == FIELDS[0]:
            pending[key] = {}
        if key not in pending:
            continue
        pending[key][kind] = float(seconds)
        if kind == FIELDS[-1]:
            values = pending.pop(key)
            if all(f in values for f in FIELDS):
                last = values
    if last is None or pending:
        raise ValueError("No comparable completed VFS command list yet")
    return last


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steamapps", type=Path, default=Path.home() / ".steam/steam/steamapps")
    opts = parser.parse_args()
    data = "AppData/Roaming/" + TITLE + "/VFSTimings.csv"
    path = opts.steamapps / "compatdata/2537590/pfx/drive_c/users/steamuser" / data
    host = last_complete(path.read_text(errors="replace"))
    device = "files/imagefs/home/xuser/.wine/drive_c/users/xuser/" + data
    pico = last_complete(subprocess.check_output(["adb", "shell", "-T", shlex.join(
        ["run-as", "com.winlator.cmod", "grep", "Command list", device])], text=True))
    print(f"{'Last completed stage':25s} {'host s':>10s} {'PICO s':>10s} {'delta s':>10s}")
    for name in FIELDS:
        print(f"{name:25s} {host[name]:10.3f} {pico[name]:10.3f} {pico[name] - host[name]:10.3f}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
