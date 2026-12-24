#!/usr/bin/env python3
"""Run bounded VFS4 observers for one already audited Direct game launch."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if __package__:
    from .boot_video_frames import device_command
else:
    from boot_video_frames import device_command


ROOT = Path(__file__).resolve().parent.parent
PLAN = (
    (8, "sched-before", 75),
    (20, "video-frame-interval", 55),
    (60, "thread-faults-vfs4", 30),
    (86, "sched-after", 75),
)


def watch_progress(path):
    try:
        text = path.read_text(encoding="ascii")
    except FileNotFoundError:
        return None
    lines = text.splitlines()
    if not text.endswith("\n"):
        lines = lines[:-1]
    if not lines:
        return None
    columns = lines[0].split()
    age_index = columns.index("age_s")
    phase_index = columns.index("vfs_done")
    begin = None
    latest = None
    for line in lines[1:]:
        fields = line.split()
        if len(fields) != len(columns):
            continue
        age, phase = fields[age_index], fields[phase_index]
        if not age.isdigit() or not phase.isdigit():
            continue
        age, phase = int(age), int(phase)
        if phase == 3 and begin is None:
            begin = age
        latest = (age, phase)
    return (*latest, begin) if latest else None


def stopped(run):
    return any((run / marker).exists() for marker in ("stop-pair", "stop-sched"))


def observer_command(run, task):
    boot = str(run / "boot.json")
    if task in ("sched-before", "sched-after"):
        return ["record_boot_profile.py", "--sched", "--memory", "--component-roles",
                boot, str(run / f"{task}.pftrace")]
    output = str(run / f"{task}.json")
    if task == "video-frame-interval":
        return ["boot_video_frames.py", boot, str(run / "video.json"), output, "--seconds", "30"]
    if task == "thread-faults-vfs4":
        return ["boot_thread_faults.py", boot, output, "--seconds", "5"]
    raise ValueError("Unknown observer")


def run_observer(run, task, timeout):
    script, *args = observer_command(run, task)
    if stopped(run):
        return False
    with (run / f"{task}.observer.log").open("xb") as log:
        if stopped(run):
            return False
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / script), *args],
                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, check=True)
    return True


def schedule(run, deadline):
    end = time.monotonic() + deadline
    complete = True
    for offset, task, timeout in PLAN:
        while not stopped(run) and time.monotonic() < end:
            progress = watch_progress(run / "watch")
            if progress:
                age, phase, vfs3 = progress
                if phase >= 4:
                    print("Stopped observers at VFS4 completion.", flush=True)
                    return 1
                if vfs3 is not None and age >= vfs3 + offset:
                    break
            time.sleep(min(2, max(0, end - time.monotonic())))
        else:
            print("Stopped observers before all windows completed.", flush=True)
            return 1
        if age > vfs3 + offset + 7:
            print(f"Skipped late {task} at observed age {age}s.", flush=True)
            complete = False
            continue
        remaining = end - time.monotonic()
        if stopped(run) or remaining <= 0:
            return 1
        print(f"Starting {task} at observed age {age}s.", flush=True)
        try:
            if not run_observer(run, task, min(timeout, remaining)):
                return 1
        except (OSError, subprocess.SubprocessError):
            print(f"{task} failed. See its local observer log.", flush=True)
            complete = False
    return 0 if complete else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--deadline", type=int, default=350, help="maximum foreground runtime in seconds")
    args = parser.parse_args()
    build = ROOT / "build"
    run = args.run.resolve()
    if not os.environ.get("ANDROID_SERIAL") or run == build or not run.is_relative_to(build):
        parser.error("Select an authorized device and a local build subdirectory")
    if args.deadline <= 0:
        parser.error("Deadline must be positive")
    os.umask(0o077)
    try:
        boot = json.loads((run / "boot.json").read_text(encoding="ascii"))
        audit = json.loads((run / "video.json").read_text(encoding="ascii"))
        device_command(boot, audit, 30)
    except (OSError, ValueError, KeyError, TypeError):
        parser.error("Complete the same-run hardware video audit before scheduling")
    try:
        return schedule(run, args.deadline)
    except (OSError, ValueError):
        parser.error("Could not read the local stage observations")


if __name__ == "__main__":
    raise SystemExit(main())
