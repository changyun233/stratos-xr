#!/usr/bin/env python3
"""Sample Direct's Android thermal state and CPU frequency caps."""

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

if __package__:
    from . import pico_boot
else:
    import pico_boot


STATUS = re.compile(rb"^\s*Thermal Status:\s*([0-6])\s*$", re.M)
CAPS = re.compile(rb"^cpu([56])_cap_khz=([0-9]+)$", re.M)


class IdentityLost(ValueError):
    """The observed Direct launch ended or was replaced."""


def sample(adb, boot):
    try:
        identity = pico_boot.read_identity(adb, boot["pid"])
    except (ValueError, subprocess.CalledProcessError) as error:
        raise IdentityLost("Could not validate the original Direct game identity") from error
    if identity.start_ticks != boot["start_ticks"] or identity.build_id != boot["build_id"]:
        raise IdentityLost("Direct game launch changed")
    before = pico_boot.read_clock(adb)
    # Parse on-device so app and sensor details never enter the observation file.
    raw = pico_boot.shell(adb, """dumpsys thermalservice | sed -n '/^ *Thermal Status:/p'
for cpu in 5 6; do
    path=/sys/devices/system/cpu/cpu"$cpu"/cpufreq/scaling_max_freq
    if test -r "$path"; then
        printf 'cpu%s_cap_khz=%s\n' "$cpu" "$(cat "$path")"
    fi
done
""")
    after = pico_boot.read_clock(adb)
    hits = STATUS.findall(raw)
    if len(hits) != 1 or after.earliest_ns < before.earliest_ns:
        raise ValueError("Missing or ambiguous Android thermal state")
    if pico_boot.read_identity(adb, identity.pid) != identity:
        raise IdentityLost("Direct game launch changed during observation")
    created = boot["process_created"]
    return {
        "status": int(hits[0]),
        "clock": boot["clock"],
        "cpu_cap_khz": {cpu.decode(): int(value) for cpu, value in CAPS.findall(raw)},
        "before": asdict(before),
        "after": asdict(after),
        "game_age_ns": {
            "earliest": max(0, before.earliest_ns - created["latest_ns"]),
            "latest": after.latest_ns - created["earliest_ns"],
        },
    }


def watch(adb, run, interval, stop_status=None):
    boot = json.loads((run / "boot.json").read_text())
    stop = run / "stop-sched"
    with (run / "thermal-watch.jsonl").open("x", buffering=1) as output:
        while not stop.exists():
            try:
                row = sample(adb, boot)
            except IdentityLost:
                row = {"status": None, "reason": "launch_identity_unavailable"}
                print(json.dumps(row), file=output)
                print(json.dumps(row), flush=True)
                return 1
            except (KeyError, OSError, ValueError, subprocess.SubprocessError):
                row = {"status": None, "reason": "thermal_observation_unavailable"}
            too_hot = (stop_status is not None and row["status"] is not None
                       and row["status"] >= stop_status)
            if too_hot:
                stop.touch(exist_ok=True)
            print(json.dumps(row), file=output)
            print(json.dumps(row), flush=True)
            if too_hot:
                return 2
            time.sleep(interval)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Existing run directory containing boot.json")
    parser.add_argument("--interval", type=int, choices=range(15, 26), default=20)
    parser.add_argument("--stop-status", type=int, choices=range(1, 7),
                        help="Optionally stop pending traces at or above this observed Android status")
    opts = parser.parse_args()
    serial = os.environ.get("ANDROID_SERIAL")
    if not serial:
        parser.error("Select the authorized PICO using ANDROID_SERIAL")
    try:
        return watch(["adb", "-s", serial], opts.run, opts.interval, opts.stop_status)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
