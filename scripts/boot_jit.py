#!/usr/bin/env python3
"""Attribute PICO PMU leaves to stable FEX CodeBuffer generations."""
import argparse
import collections
import csv
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess

if __package__:
    from . import boot_ir, boot_profile as profile, boot_compare as boot, boot_stages as stages, fex_profile_device as device
else:
    import boot_ir, boot_profile as profile, boot_compare as boot, boot_stages as stages, fex_profile_device as device

RETIRED = 1 << 63
LOG = struct.Struct("<8s383Q")


def tag(base, size):
    # Same FNV-1a fingerprint as the producer. For local correlation only.
    value = 14695981039346656037
    for byte in struct.pack("<QQ", base, size):
        value = (value ^ byte) * 1099511628211 & ((1 << 64) - 1)
    return value & (RETIRED - 1) | 1


def entries(raw):
    if len(raw) < 1024 + LOG.size:
        raise ValueError("Truncated JIT generation log")
    magic, count, *words = LOG.unpack_from(raw, 1024)
    if magic != b"STFXJIT1" or count > len(words) or any(words[count:]):
        raise ValueError("Invalid or exhausted JIT generation log")
    if any(not word & 1 for word in words[:count]):
        raise ValueError("Unpublished JIT generation")
    return words[:count]


def stable(before, after):
    if len(before) > len(after):
        raise ValueError("Generation count regressed")
    kept = {}
    for generation, (old, new) in enumerate(zip(before, after)):
        if new not in (old, old | RETIRED):
            raise ValueError("JIT generation changed or resurrected")
        if not new & RETIRED:
            if new in kept:
                raise ValueError("Ambiguous live allocation")
            kept[new] = generation
    return kept


def read_snapshot(path, identity):
    meta = boot.load_json(path.with_suffix(".json"))
    raw = path.read_bytes()
    if (type(meta["wine_pid"]) is not int or not 0 < meta["wine_pid"] < 2**32
            or stages.identity(meta) != identity or meta["clock"] != stages.CLOCK
            or meta["sha256"] != hashlib.sha256(raw).hexdigest()):
        raise ValueError("Snapshot identity or digest mismatch")
    device.decode(raw, meta["wine_pid"], "oryon-jit")
    first = boot.read_bounds(meta["before"], "before")
    last = boot.read_bounds(meta["after"], "after")
    if first.latest_ns >= last.earliest_ns:
        raise ValueError("Invalid snapshot clock")
    return entries(raw), meta["wine_pid"], first, last


# Range endpoints stay in the local subprocess pipe. Never emit them in reports.
LEAF_SQL = """
WITH events AS (
  SELECT perf_session_id, min(name) AS event
  FROM perf_counter_track WHERE is_timebase=1
  GROUP BY perf_session_id HAVING count(DISTINCT name)=1
), samples AS (
  SELECT event,
         CASE WHEN t.tid=p.pid THEN 'main'
              WHEN t.name GLOB 'ACE: WorkerThr*' THEN 'worker'
              WHEN t.name GLOB 'ACE: LongWorke*' THEN 'long_worker'
              WHEN t.name GLOB 'ACE: Render*' THEN 'render'
              ELSE 'other' END AS role,
         CASE WHEN m.end>m.start AND f.rel_pc>=0 THEN
              CASE WHEN m.name='' THEN 'anonymous' ELSE 'named' END
              ELSE 'missing' END AS category,
         m.start AS base, m.end-m.start AS bytes, f.rel_pc,
         m.name AS module, m.build_id, f.name AS frame
  FROM perf_sample s JOIN events USING(perf_session_id)
  JOIN thread t USING(utid) JOIN process p USING(upid)
  LEFT JOIN stack_profile_callsite c ON c.id=s.callsite_id
  LEFT JOIN stack_profile_frame f ON f.id=c.frame_id
  LEFT JOIN stack_profile_mapping m ON m.id=f.mapping
  WHERE p.pid=__PID__
)
"""

JIT_SQL = LEAF_SQL + """
SELECT event,role,category,base,bytes,{offset} AS bucket,count(*) AS n
FROM samples GROUP BY event,role,category,base,bytes,bucket ORDER BY event,role,category,base,bytes,bucket
"""


def summarize(rows, tags, previous=None, operations=None):
    neighbors = collections.defaultdict(collections.Counter)
    ir = collections.defaultdict(collections.Counter)
    by_bucket = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    counts = collections.defaultdict(collections.Counter)
    matched = {}
    hist = collections.defaultdict(collections.Counter)
    for row in rows:
        category = row["category"]
        if category == "anonymous":
            key = (int(row["base"]), int(row["bytes"]))
            fingerprint = tag(*key)
            if fingerprint in tags:
                if matched.setdefault(fingerprint, key) != key:
                    raise ValueError("Ambiguous range fingerprint")
                category = "fex_buffer"
                stream = row["event"], row["role"]
                offset = int(row["bucket"])
                bucket = tags[fingerprint], fingerprint, offset // 64 if operations else offset
                hist[stream][bucket] += int(row["n"])
                if operations:
                    op = operations.lookup(tags[fingerprint], key[1], offset)
                    ir[stream][op] += int(row["n"])
                    if op == "LOADMEM":
                        prev = operations.lookup(tags[fingerprint], key[1], offset - 4) if offset else None
                        nxt = operations.lookup(tags[fingerprint], key[1], offset + 4) if offset + 4 < key[1] else None
                        if "LOADMEM" in (prev, nxt):
                            neighbors[stream]["adjacent_load"] += int(row["n"])
                        if prev == "ADDSHIFT":
                            neighbors[stream]["after_addshift"] += int(row["n"])
                    by_bucket[stream][bucket][op] += int(row["n"])
        counts[row["event"], row["role"]][category] += int(row["n"])
    overlap = {}
    if previous is not None:
        for key in counts:
            if key in previous:
                overlap[key] = sum(hist[key][bucket] for bucket in previous[key])
        previous.clear()
        previous.update({k: [b for b, _ in v.most_common(8)] for k, v in hist.items()})
    results = [dict(event=event, role=role, total=sum(c.values()), fex_buffer=c["fex_buffer"],
                 previous_top8_samples=overlap.get((event, role)),
                 top8_samples=sum(n for _, n in hist[event, role].most_common(8)),
                 buckets=len(hist[event, role]), anonymous=c["anonymous"], named=c["named"], missing=c["missing"])
            for (event, role), c in sorted(counts.items())]

    if operations:
        for result in results:
            key = result["event"], result["role"]
            top = collections.Counter()
            for bucket, _ in hist[key].most_common(8):
                top.update(by_bucket[key][bucket])
            result["loadmem_neighbors"] = dict(neighbors[key])
            result["ir"] = dict(ir[key].most_common())
            result["top8_ir"] = dict(top.most_common())
    return results


def analyze(processor, trace, record, watch, previous=None, operations=None):
    run = stages.read_run(record, boot.PICO)
    marks, end = profile.read_watch(watch, run)
    meta = boot.load_json(trace.with_suffix(".capture.json"))
    bracket = profile.capture_bracket(meta, record, trace.stat().st_size)
    identity = stages.identity(record)
    pre, pid, _, left = read_snapshot(trace.with_name(trace.stem + "-pre.bin"), identity)
    post, pid2, right, _ = read_snapshot(trace.with_name(trace.stem + "-post.bin"), identity)
    if pid != pid2 or left.latest_ns >= bracket[0].earliest_ns or right.earliest_ns <= bracket[1].latest_ns:
        raise ValueError("Need two same-process snapshots surrounding the trace")
    tags = stable(pre, post)
    quality = profile.evaluate(profile.query(processor, trace, record["pid"]), run, marks, end, capture=bracket)
    if quality["quality"] != "profile_and_scheduler" or quality["issues"]:
        raise ValueError("Incomplete profile or uncertain timing")
    query = JIT_SQL.format(offset="rel_pc" if operations else "rel_pc/64").replace("__PID__", str(record["pid"]))
    if operations:
        device.decode(operations.final, pid, "oryon-ir")
        stable(post, entries(operations.final))
    result = subprocess.run([str(processor.resolve()), "query", "--no-agent", "--format", "csv",
                             str(trace.resolve()), query], capture_output=True, text=True, timeout=45, check=True)
    rows = summarize(csv.DictReader(io.StringIO(result.stdout)), tags, previous, operations)
    expected = {"cache-misses", "branch-misses"} if meta.get("misses") is True else {"cpu-cycles", "instructions"}
    if {row["event"] for row in rows if row["role"] == "main"} != expected:
        raise ValueError("Missing main-thread PMU stream")
    return dict(trace=trace.name, age_s=quality["boottime_window"]["process_age_s"], phase=quality["boottime_window"]["phase"], stable_buffers=len(tags),
                generations=[len(pre), len(post)], samples=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace-processor", type=Path, required=True)
    parser.add_argument("--ir", type=Path, help="Archived oryon-ir directory from this launch")
    parser.add_argument("boot", type=Path)
    parser.add_argument("watch", type=Path)
    parser.add_argument("traces", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        record = boot.load_json(args.boot)
        watch = args.watch.read_text(encoding="ascii")
        previous = {}
        reports = []
        operations = boot_ir.Operations(args.ir) if args.ir else None
        for trace in args.traces:
            item = analyze(args.trace_processor, trace, record, watch, previous, operations)
            if reports and item["age_s"][0] <= reports[-1]["age_s"][1]:
                raise ValueError("Supply disjoint traces in chronological order")
            reports.append(item)
        print(json.dumps(reports, indent=2))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
