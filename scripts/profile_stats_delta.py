#!/usr/bin/env python3
"""Difference saved FEX ProfileStats pages with same-launch BOOTTIME sidecars."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import stat
import sys

if __package__:
    from . import boot_compare as boot
else:
    import boot_compare as boot

READER = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/probes/fex-profile-stats/read.py"))
COUNTERS = READER["COUNTERS"]
CAUSES_COUNTERS = READER["CAUSES_COUNTERS"]
EXEC_COUNTERS = READER["EXEC_COUNTERS"]
EXEC_TIMING_BUCKETS = READER["EXEC_TIMING_BUCKETS"]
EXEC_TIMING_COUNTERS = READER["EXEC_TIMING_COUNTERS"]
FILE_BYTES = READER["FILE_BYTES"]
LIFETIME = ("started", "retired", "dropped", "peak_live", "epoch")
CLOCK = "CLOCK_BOOTTIME"
NS_PER_SECOND = 1_000_000_000
METADATA_FIELDS = {"schema_version", "clock", "pid", "start_ticks", "wine_pid", "build_id", "before", "after", "sha256"}


@dataclass(frozen=True)
class Observation:
    identity: tuple[int, int, int, str]
    window: boot.Bounds
    page: dict


def unsigned(value, name, maximum):
    if type(value) is not int or not 0 < value <= maximum:
        raise ValueError(f"invalid {name}")
    return value


def metadata(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate sidecar field")
            result[key] = value
        return result

    data = json.loads(raw, object_pairs_hook=unique)
    if (not isinstance(data, dict) or set(data) != METADATA_FIELDS or type(data["schema_version"]) is not int
            or data["schema_version"] != 1 or data["clock"] != CLOCK):
        raise ValueError("expected a version 1 CLOCK_BOOTTIME sidecar")
    pid = unsigned(data["pid"], "Android PID", 2**32 - 1)
    start = unsigned(data["start_ticks"], "Android process start tick", 2**64 - 1)
    wine = unsigned(data["wine_pid"], "Wine PID", 2**32 - 1)
    build = data["build_id"]
    if not isinstance(build, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", build):
        raise ValueError("invalid Steam build ID")
    digest = data["sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("invalid sidecar SHA-256")
    before = boot.read_bounds(data["before"], "before")
    after = boot.read_bounds(data["after"], "after")
    if before.earliest_ns > after.earliest_ns or before.latest_ns > after.latest_ns:
        raise ValueError("sidecar capture clock went backwards")
    return (pid, start, wine, build), boot.Bounds(before.earliest_ns, after.latest_ns), digest


def read_small(path, maximum, *, exact=False):
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum
                or (exact and info.st_size != maximum)):
            raise ValueError("expected a bounded regular export file of the correct size")
        data = stream.read(maximum + 1)
        if len(data) != info.st_size:
            raise ValueError("export changed size while reading")
        return data


def read(path):
    if path.suffix != ".bin":
        raise ValueError("expected a .bin sample with a same-prefix .json sidecar")
    sidecar = read_small(path.with_suffix(".json"), 8192)
    identity, window, expected = metadata(sidecar)
    payload = read_small(path, FILE_BYTES, exact=True)
    if sha256(payload).hexdigest() != expected:
        raise ValueError("profile bytes do not match the sidecar SHA-256")
    return Observation(identity, window, READER["decode"](payload, identity[2]))


def increments(old, new, keys, label):
    changes = {key: new[key] - old[key] for key in keys}
    if any(change < 0 for change in changes.values()):
        raise ValueError(f"{label} went backwards; export or counter continuity is unverified")
    return changes


def timer_ns(deltas, hz):
    return {key.removesuffix("_ticks"): delta * NS_PER_SECOND // hz
            for key, delta in deltas.items() if key.endswith("_ticks")}


def by_thread(old, new, tid, lifetime, hz):
    left, right = (next((row for row in page["threads"] if row["tid"] == tid), None) for page in (old, new))
    if left is None or right is None:
        return {"wine_tid": tid, "status": "unverified", "reason": "TID is not live in both snapshots"}
    if lifetime["started"] and lifetime["retired"]:
        return {"wine_tid": tid, "status": "unverified", "reason": "thread creation and retirement allow TID reuse"}
    change = increments(left, right, COUNTERS, "selected thread counters")
    return {"wine_tid": tid, "status": "observed", "counters": change, "timer_ns": timer_ns(change, hz)}


def difference(first, last, tid=None):
    if first.identity != last.identity:
        raise ValueError("exports must be from the same Android launch, Wine PID and Steam build")
    if last.window.earliest_ns <= first.window.latest_ns:
        raise ValueError("capture windows overlap or are not in chronological order")
    old, new = first.page, last.page
    hz = old["counter_hz"]
    if (old["version"], old["capacity"], hz) != (new["version"], new["capacity"], new["counter_hz"]):
        raise ValueError("profile format, capacity or timer frequency changed")
    lifetime = increments(old, new, LIFETIME, "profile lifecycle counts")
    retired = increments(old["retired_totals"], new["retired_totals"], COUNTERS, "retired counters")
    if not lifetime["retired"] and any(retired.values()):
        raise ValueError("retired counters changed without any thread retirement")
    if not lifetime["started"] and lifetime["peak_live"]:
        raise ValueError("peak live count increased without any thread registration")
    old_threads = {thread["tid"]: thread for thread in old["threads"]}
    new_threads = {thread["tid"]: thread for thread in new["threads"]}
    if (len(old_threads.keys() - new_threads.keys()) > lifetime["retired"]
            or len(new_threads.keys() - old_threads.keys()) > lifetime["started"]):
        raise ValueError("live TID changes exceed recorded thread registrations or retirements")
    if not lifetime["started"] or not lifetime["retired"]:
        for key in old_threads.keys() & new_threads.keys():
            increments(old_threads[key], new_threads[key], COUNTERS, "continuing slot counters")
    totals = increments(old["totals"], new["totals"], COUNTERS, "profile totals")
    result = {
        "elapsed_boottime": boot.report_duration(last.window.since(first.window)),
        "coverage": "dropped_registrations_observed" if new["dropped"] else "no_drops_recorded",
        "lifecycle_delta": {**lifetime, "live": new["live"] - old["live"]},
        "totals": totals,
        "timer_ns": timer_ns(totals, hz),
    }
    if "causes" in old and "causes" in new:
        result["causes"] = increments(old["causes"], new["causes"], CAUSES_COUNTERS, "profile causes counters")
    old_exec, new_exec = old.get("exec_pages"), new.get("exec_pages")
    if (old_exec is None) != (new_exec is None):
        raise ValueError("exec_pages extension is missing from one export")
    if old_exec is not None and new_exec is not None:
        result["exec_pages"] = increments(old_exec, new_exec, EXEC_COUNTERS, "exec_pages counters")
    old_timing, new_timing = old.get("exec_timing"), new.get("exec_timing")
    if (old_timing is None) != (new_timing is None):
        raise ValueError("exec_timing extension is missing from one export")
    if old_timing is not None and new_timing is not None:
        timing = {
            bucket: increments(old_timing[bucket], new_timing[bucket], EXEC_TIMING_COUNTERS, f"exec_timing {bucket} counters")
            for bucket in EXEC_TIMING_BUCKETS
        }
        result["exec_timing"] = timing
        result["exec_timing_ns"] = {bucket: timer_ns(counts, hz) for bucket, counts in timing.items()}
    if tid is not None:
        result["selected_thread"] = by_thread(old, new, tid, lifetime, hz)
    return result


def analyze(samples, tid=None):
    if len(samples) < 2:
        raise ValueError("at least two chronological profile exports are required")
    if tid is not None:
        unsigned(tid, "Wine thread ID", 2**32 - 1)
    return {
        "clock": CLOCK,
        "counter_hz": samples[0].page["counter_hz"],
        "consistency": "validated_export_structure_live_counters_approximate",
        "samples": [{"window": boot.report_duration(sample.window), "epoch": sample.page["epoch"],
                     "live": sample.page["live"], "dropped_total": sample.page["dropped"]} for sample in samples],
        "deltas": [difference(a, b, tid) for a, b in zip(samples, samples[1:])],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, nargs="+", help="ordered sample.bin files with corresponding sample.json sidecars")
    parser.add_argument("--wine-tid", type=int, help="independently identified Wine window thread ID")
    args = parser.parse_args(argv)
    try:
        result = analyze([read(path) for path in args.samples], args.wine_tid)
    except (OSError, ValueError) as error:
        detail = error.strerror if isinstance(error, OSError) else str(error)
        print(f"profile_stats_delta: {detail}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
