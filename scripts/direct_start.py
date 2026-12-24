#!/usr/bin/env python3
"""Observe the Chinese Direct Start screen, optionally invoking press-start once."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

if __package__:
    from . import boot_stages, pico_boot
else:
    import boot_stages
    import pico_boot


def read_frame(path):
    import cv2
    frame = cv2.imread(str(path))
    if frame is None or frame.shape != (1080, 1920, 3):
        raise ValueError("Expected a 1920x1080 PICO capture")
    return frame


def labels(frame):
    """Local reference at the original neutral headset pose. No screenshots in Git."""
    import cv2
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    result = (gray[928:951, 1039:1107], gray[922:945, 1347:1382])
    if any(tile.std() < 30 for tile in result) or not matches(frame, result):
        raise ValueError("Reference must show the two blue buttons at the calibration pose")
    return result


def matches(frame, templates, *, highlighted=False):
    import cv2
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    # Small headset roll changes the longer Accessibility label most.
    return any(match_pose(frame, gray, templates, angle, highlighted) for angle in (0, 4, -4))


def match_pose(frame, gray, templates, angle, highlighted):
    import cv2
    positions = []
    for tile, left in zip(templates, (900, 1200)):
        if angle:
            h, w = tile.shape
            matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
            tile = cv2.warpAffine(tile, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)
        selected = highlighted and left == 1200
        if selected:
            tile = 255 - tile
        region = gray[625:1030, left:left + 350]
        scores = cv2.matchTemplate(region, tile, cv2.TM_CCOEFF_NORMED)
        _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
        if score < (0.82 if left == 900 else 0.90):
            return False
        x, y = left + dx, 625 + dy
        # Start rises and inverts on hover. Require the expected state of both tiles.
        b, g, r = cv2.mean(frame[y + 26:y + 56, x:x + 100])[:3]
        if selected:
            if min(b, g, r) < 190 or max(b, g, r) - min(b, g, r) > 15:
                return False
        elif not (b > g + 40 and g > r + 18 and b > 100):
            return False
        positions.append((x, y))
    (ax, ay), (sx, sy) = positions
    rise = 42 if highlighted else 6
    return 290 <= sx - ax <= 325 and abs(sy - ay + rise + 5 * angle) <= 13


def capture(serial, templates, highlighted, display_capture=False):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "view.png"
        options = [] if display_capture else ["--spatial", "--size", "1920x1080"]
        subprocess.run(["pico-cli", "capture", "screenshot", *options, "--device", serial, "--out", str(path)],
                       check=True, capture_output=True, timeout=15)
        return matches(read_frame(path), templates, highlighted=highlighted)


def observe(record, serial, templates, attempts, press, *, highlighted=False, display_capture=False):
    adb = ["adb", "-s", serial]
    pid, ticks, build = boot_stages.identity(record)

    def check():
        current = pico_boot.read_identity(adb)
        if (current.pid, current.start_ticks, current.build_id) != (pid, ticks, build):
            raise ValueError("PICO game launch changed")

    check()
    marks = {key: record[key] for key in ("schema_version", "clock", "pid", "start_ticks", "build_id")}
    events = marks["milestones"] = {}
    previous = False
    for attempt in range(attempts):
        if attempt:
            time.sleep(0.5)
        before = pico_boot.read_clock(adb)
        try:
            found = capture(serial, templates, highlighted, display_capture)
        except subprocess.SubprocessError as error:
            raise ValueError("Start screenshot failed before sending input") from error
        after = pico_boot.read_clock(adb)
        check()
        if found and previous:
            events["start_confirmed"] = {"earliest_ns": before.earliest_ns, "latest_ns": after.latest_ns}
            if press:
                begin = pico_boot.read_clock(adb)
                subprocess.run(["bash", str(Path(__file__).with_name("live-probe.sh")),
                                "press-start", serial], check=True, timeout=30, capture_output=True)
                end = pico_boot.read_clock(adb)
                check()
                events["start_clicked"] = {"earliest_ns": begin.earliest_ns, "latest_ns": end.latest_ns}
            boot_stages.read_marks(marks, record)
            return marks
        previous = found
    raise ValueError("No consecutive Start matches, no input sent")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("watch", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("marks", type=Path)
    parser.add_argument("--serial", default=os.getenv("ANDROID_SERIAL"))
    parser.add_argument("--attempts", type=int, default=12)
    parser.add_argument("--press", action="store_true")
    parser.add_argument("--highlighted", action="store_true",
                        help="Require highlighted white Start and blue Accessibility for a separate observation")
    parser.add_argument("--display-capture", action="store_true",
                        help="Use the official display screenshot of the verified game foreground")
    opts = parser.parse_args()
    if not opts.serial or not 2 <= opts.attempts <= 60:
        parser.error("Set ANDROID_SERIAL or --serial and use 2 to 60 attempts")
    try:
        record = json.loads(opts.boot.read_text())
        run = boot_stages.read_run(record, boot_stages.boot.PICO)
        if run.menu_ready is not None or run.process_created is None:
            raise ValueError("Expected a live boot record before menu confirmation")
        stages, _ = boot_stages.read_watch(opts.watch.read_text(), run.process_created)
        if "vfs4_completed" not in stages:
            raise ValueError("Wait for VFS4 in the same launch's watch log")
        templates = labels(read_frame(opts.reference))
        # Reserve before sending input. Never retry an ambiguous delivery.
        with opts.marks.open("x") as out:
            result = observe(record, opts.serial, templates, opts.attempts, opts.press,
                             highlighted=opts.highlighted, display_capture=opts.display_capture)
            json.dump(result, out, indent=2)
            out.write("\n")
    except subprocess.SubprocessError:
        parser.error("Device command failed. Check game state before retrying.")
    except (ValueError, OSError, ImportError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
