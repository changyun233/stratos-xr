#!/usr/bin/env python3
"""Diagnose complete vkd3d WSI intervals. Use window_fps.py for actual game FPS."""
import argparse
import csv
import json
from pathlib import Path

SYNC = ("sync0", "sync1", "sync2", "sync3", "sync4", "sync_other")
MODES = ("immediate", "mailbox", "fifo", "fifo_relaxed", "fifo_latest_ready", "other_mode")
SITES = ("total", "enqueue_to_callback", "previous_request", "latency_handle", "request_done",
         "late_acquire", "early_acquire", "blit_slot", "present_fence", "queue_lock", "blit_submit",
         "queue_present", "wait_present", "wait_blit", "limit_sleep", "limit_spin")
COLUMNS = ("start_ns", "end_ns", "role", "partial", "first_request", "last_request", "requests",
           "successful_present", "done_timeouts", *SYNC, *MODES,
           *(site + suffix for site in SITES for suffix in ("_calls", "_ns", "_max_ns")))
ROLES = ("app", "queue", "waiter")


def read(stream):
    reader = csv.DictReader(stream, strict=True)
    if tuple(reader.fieldnames or ()) != COLUMNS:
        raise ValueError("Unexpected WSI header")
    last = {}
    for fields in reader:
        if None in fields or any(not s or not s.isascii() or not s.isdecimal()
                                 for k, s in fields.items() if k != "role"):
            raise ValueError(f"Malformed WSI row {reader.line_num}")
        role = fields.pop("role")
        row = {k: int(v) for k, v in fields.items()}
        n = row["requests"]
        if (role not in ROLES or row["partial"] > 1 or not n or row["start_ns"] >= row["end_ns"]
                or row["last_request"] - row["first_request"] + 1 != n or not row["first_request"]
                or sum(row[k] for k in SYNC) != n or row["total_calls"] != n or row["done_timeouts"] > n
                or sum(row[k] for k in MODES) != row["successful_present"]
                or row["successful_present"] > (n if role == "queue" else 0)):
            raise ValueError(f"Inconsistent request accounting at row {reader.line_num}")
        for k in SITES:
            count, total, peak = (row[k + suffix] for suffix in ("_calls", "_ns", "_max_ns"))
            if not peak <= total <= peak * count:
                raise ValueError(f"Inconsistent {k} at row {reader.line_num}")
        if role in last and (row["start_ns"] != last[role]["end_ns"] or last[role]["partial"]
                             or row["first_request"] != last[role]["last_request"] + 1):
            raise ValueError(f"Discontinuous {role} summary at row {reader.line_num}")
        last[role] = row
        yield role, row


def summarize(rows, start_ns, end_ns):
    if start_ns < 0 or end_ns <= start_ns:
        raise ValueError("Invalid diagnostic interval")
    # Each producer has independent window boundaries. Never prorate a row
    # that straddles a scene transition or add waits on different threads.
    groups = {role: [] for role in ROLES}
    for role, row in rows:
        if not row["partial"] and start_ns <= row["start_ns"] and row["end_ns"] <= end_ns:
            groups[role].append(row)
    if not groups["app"] or not groups["queue"]:
        raise ValueError("No complete app and queue bins in this interval")
    result = {}
    for role, bins in groups.items():
        if not bins:
            continue

        def total(key):
            return sum(b[key] for b in bins)

        stats = {}
        for name in SITES:
            count = total(name + "_calls")
            if count:
                ns = total(name + "_ns")
                stats[name] = dict(calls=count, total_ns=ns, ms_per_call=round(ns / count / 1e6, 4),
                                   ms_per_request=round(ns / total("requests") / 1e6, 4),
                                   peak_ms=max(b[name + "_max_ns"] for b in bins) / 1e6)
        result[role] = dict(start_ns=bins[0]["start_ns"], end_ns=bins[-1]["end_ns"],
                            first_request=bins[0]["first_request"], last_request=bins[-1]["last_request"],
                            requests=total("requests"), done_timeouts=total("done_timeouts"),
                            successful_present=total("successful_present"),
                            sync={k: total(k) for k in SYNC if total(k)},
                            requested_modes={k: total(k) for k in MODES if total(k)}, sites=stats)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary_csv", type=Path)
    parser.add_argument("start_ns", type=int, help="inclusive Wine QPC nanoseconds")
    parser.add_argument("end_ns", type=int, help="inclusive Wine QPC nanoseconds")
    args = parser.parse_args()
    try:
        with args.summary_csv.open("r", encoding="ascii", newline="") as f:
            print(json.dumps(summarize(read(f), args.start_ns, args.end_ns), indent=2))
    except (ValueError, csv.Error, OSError) as exc:
        parser.error(str(exc))
