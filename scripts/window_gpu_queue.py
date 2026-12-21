#!/usr/bin/env python3
"""Summarize a numeric window-gpu-queue CSV by its original Present request."""

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path
import sys


HEADER = "kind,frame,host_ns,attempts,submitted,presented,submit,gpu_ns".split(",")


@dataclass(frozen=True)
class Frame:
    attempts: int
    submitted: int
    presented: int


def summarize(path):
    frames = {}
    results = {}
    with path.open(encoding="ascii", newline="") as source:
        reader = csv.reader(source, strict=True)
        if next(reader, None) != HEADER:
            raise ValueError("unexpected queue diagnostic header")
        for fields in reader:
            if len(fields) != len(HEADER) or any(not digit.isdecimal() or len(digit) > 20 for digit in fields):
                raise ValueError(f"invalid numeric row {reader.line_num}")
            kind, frame, timestamp, attempts, submitted, presented, submit, duration = map(int, fields)
            if not frame or not timestamp or any(int(field) >= 1 << 64 for field in fields):
                raise ValueError(f"invalid counter in row {reader.line_num}")
            if kind == 0 and not (submit or duration) and presented in (0, 1, 2) and submitted <= attempts:
                if frame in frames:
                    raise ValueError(f"duplicate frame marker at row {reader.line_num}")
                frames[frame] = Frame(attempts, submitted, presented)
            elif kind == 1 and submit and not (attempts or submitted or presented):
                batch = results.setdefault(frame, {})
                if submit in batch:
                    raise ValueError(f"duplicate batch result at row {reader.line_num}")
                batch[submit] = duration
            else:
                raise ValueError(f"invalid record kind or fields in row {reader.line_num}")
    if not frames or results.keys() - frames.keys():
        raise ValueError("missing frame boundary")
    for frame, counts in sorted(frames.items()):
        batch = results.get(frame, {})
        if len(batch) > counts.submitted or any(submit > counts.attempts for submit in batch):
            raise ValueError(f"inconsistent submitted batch count for frame {frame}")
        slowest = max(batch, key=lambda submit: (batch[submit], -submit)) if batch else None
        complete = counts.presented == 1 and len(batch) == counts.attempts and bool(counts.attempts)
        yield (frame, counts.presented, counts.attempts, counts.submitted, len(batch),
               counts.attempts - counts.submitted, counts.submitted - len(batch), int(complete),
               slowest, batch.get(slowest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="one locally exported window-gpu-queue CSV")
    args = parser.parse_args()
    try:
        rows = list(summarize(args.csv))
    except UnicodeDecodeError:
        parser.error("expected an ASCII numeric queue CSV")
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("frame", "presented", "attempts", "submitted", "measured", "skipped",
                     "missing_readback", "complete", "slowest_measured_batch", "max_measured_gpu_span_ns"))
    writer.writerows(rows)


if __name__ == "__main__":
    main()
