#!/usr/bin/env python3
"""Schedule read-only Perfetto windows for one authorized Direct diagnostic run."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import time

REPO = Path(__file__).resolve().parent.parent
PLAN = {3: (12, 52, 92), 4: (12, 55, 95)}


def observations(path):
    try:
        text = path.read_text(encoding="ascii")
    except FileNotFoundError:
        return []
    lines = text.splitlines()
    if not text.endswith("\n"):
        lines = lines[:-1]
    if not lines:
        return []
    header = lines[0].split()
    age, phase = header.index("age_s"), header.index("vfs_done")
    rows = []
    for line in lines[1:]:
        columns = line.split()
        if len(columns) != len(header) or not columns[age].isdigit():
            continue
        if columns[phase].isdigit():
            rows.append((int(columns[age]), int(columns[phase])))
    return rows


def confirmed_start(path):
    try:
        data = json.loads(path.read_text(encoding="ascii"))
    except (FileNotFoundError, json.JSONDecodeError):
        return False
    return "start_confirmed" in data.get("milestones", {})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--deadline", type=int, default=780)
    args = parser.parse_args()
    run = args.run.resolve()
    if not run.is_relative_to(REPO / "build") or not os.environ.get("ANDROID_SERIAL"):
        parser.error("Use an existing build subdirectory and select the approved serial")
    stop = run / "stop-sched"
    pending = [(phase, offset) for phase, offsets in PLAN.items() for offset in offsets]
    stop_at = time.monotonic() + args.deadline
    while pending and time.monotonic() < stop_at and not stop.exists() and not confirmed_start(run / "marks.json"):
        rows = observations(run / "watch")
        if rows:
            latest, group = rows[-1]
            for phase, offset in pending.copy():
                if phase == 3 and group >= 4:
                    pending.remove((phase, offset))
                    continue
                begin = next((age for age, done in rows if done >= phase), None)
                if begin is None or latest < begin + offset:
                    continue
                pending.remove((phase, offset))
                if latest > begin + offset + 10:
                    continue
                if stop.exists():
                    return
                name = f"vfs{phase}-plus{offset}"
                print(f"Capturing {name} at observed game age {latest}s", flush=True)
                with (run / f"{name}.record.log").open("xb") as log:
                    if stop.exists():
                        return
                    subprocess.run(["python3", "-B", str(REPO / "scripts/record_boot_profile.py"),
                                    "--sched", "--memory", "--component-roles",
                                    str(run / "boot.json"), str(run / f"{name}.pftrace")],
                                   cwd=REPO, stdout=log, stderr=subprocess.STDOUT, timeout=75, check=True)
                break
        time.sleep(2)


if __name__ == "__main__":
    main()
