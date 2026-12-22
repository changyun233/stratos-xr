"""Summarize main-thread Perfetto samples for a locally verified FEX PE mapping."""
import argparse
from bisect import bisect_right
from collections import Counter
import csv
from io import StringIO
from pathlib import Path
import re
import subprocess


def symbols(dll):
    sections = subprocess.check_output(["llvm-objdump", "-h", dll], text=True)
    text = re.search(r"^\s*\d+\s+\.text\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)", sections, re.M)
    if not text:
        raise ValueError("No .text section in FEX DLL")
    size, start = (int(x, 16) for x in text.groups())
    names = {}
    listing = subprocess.check_output(["llvm-nm", "-nC", dll], text=True)
    for line in listing.splitlines():
        match = re.match(r"^([0-9a-fA-F]+) [Tt] (.+)$", line)
        if match and not match[2].startswith("#"):
            offset = int(match[1], 16) - start
            if 0 <= offset < size:
                names[offset] = match[2].split("(")[0]
    if not names:
        raise ValueError("Expected an unstripped ARM64EC DLL")
    return size, names


def samples(trace, tid, session=None):
    if session is not None and (type(session) is not int or session < 0):
        raise ValueError("Expected a non-negative Perfetto session id")
    where = f" AND s.perf_session_id = {session}" if session is not None else ""
    sql = f"""
        SELECT m.start AS base, m.end - m.start AS bytes, f.rel_pc AS pc, count(*) AS n
        FROM perf_sample s JOIN thread t USING(utid)
        JOIN stack_profile_callsite c ON s.callsite_id = c.id
        JOIN stack_profile_frame f ON c.frame_id = f.id
        JOIN stack_profile_mapping m ON m.id = f.mapping
        WHERE t.tid = {int(tid)}{where} AND m.end > m.start AND f.rel_pc >= 0
        GROUP BY 1, 2, 3
    """
    data = subprocess.check_output(["trace_processor", "query", "--format", "csv", trace, sql], text=True)
    return csv.DictReader(StringIO(data))


def summarize(rows, base, size, names):
    offsets = sorted(names)
    total = 0
    hits = Counter()
    for row in rows:
        count = int(row["n"])
        total += count
        if int(row["base"]) != base:
            continue
        # Adjacent PE sections such as .hexpthk may share this executable range.
        if not size <= int(row["bytes"]) <= size + 8192:
            raise ValueError("Mapping length does not match the local .text section")
        pc = int(row["pc"])
        i = bisect_right(offsets, pc) - 1
        name = names[offsets[i]] if i >= 0 and pc < size else "<unresolved>"
        hits[name] += count
    if not total:
        raise ValueError("No mapped leaf samples for the selected thread")
    return total, hits


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dll", type=Path, help="Local FEX build matching the installed DLL")
    parser.add_argument("tid", type=int)
    parser.add_argument("base", type=lambda x: int(x, 0), help="Start of the executable mapping from /proc/PID/maps")
    parser.add_argument("trace", nargs="+", type=Path)
    parser.add_argument("--session", type=int, help="isolate a single perf timebase in a multi-source capture")
    args = parser.parse_args()
    try:
        size, names = symbols(args.dll)
        for trace in args.trace:
            total, hits = summarize(samples(trace, args.tid, args.session), args.base, size, names)
            label = trace.name if args.session is None else f"{trace.name} session={args.session}"
            print(label, f"{sum(hits.values())}/{total} mapped leaves in FEX")
            for name, count in hits.most_common(10):
                print(f"  {count:5d}  {name}")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")
