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


def completed(text):
    pending = {}
    records = []
    for key, kind, seconds in TIMING.findall(text):
        if kind == FIELDS[0] and key not in pending:
            pending[key] = {}
        if key not in pending or kind in pending[key]:
            raise ValueError("Missing or duplicate VFS timing")
        pending[key][kind] = float(seconds)
        if kind == FIELDS[-1]:
            values = pending.pop(key)
            if not all(f in values for f in FIELDS):
                raise ValueError("Incomplete VFS timing")
            records.append(values)
    if not records or pending:
        raise ValueError("No comparable completed VFS command list yet")
    return records


def last_complete(text):
    return completed(text)[-1]


def compare(host_text, pico_text):
    host, pico = completed(host_text), completed(pico_text)
    # The log can sit for minutes with a complete, short initialization list
    # at its tail. Do not report that as the final package mount.
    if len(host) != len(pico):
        raise ValueError(f"Different VFS stage counts (host {len(host)}, PICO {len(pico)}). "
                         "Wait for mounting to finish and check the two builds.")
    return host[-1], pico[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steamapps", type=Path, default=Path.home() / ".steam/steam/steamapps")
    opts = parser.parse_args()
    data = "AppData/Roaming/" + TITLE + "/VFSTimings.csv"
    path = opts.steamapps / "compatdata/2537590/pfx/drive_c/users/steamuser" / data
    host_text = path.read_text(errors="replace")
    device = "files/imagefs/home/xuser/.wine/drive_c/users/xuser/" + data
    pico_text = subprocess.check_output(["adb", "shell", "-T", shlex.join(
        ["run-as", "com.winlator.cmod", "grep", "Command list", device])], text=True)
    host, pico = compare(host_text, pico_text)
    print(f"{'Last completed stage':25s} {'host s':>10s} {'PICO s':>10s} {'delta s':>10s}")
    for name in FIELDS:
        print(f"{name:25s} {host[name]:10.3f} {pico[name]:10.3f} {pico[name] - host[name]:10.3f}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
