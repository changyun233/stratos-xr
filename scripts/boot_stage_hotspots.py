#!/usr/bin/env python3
"""Compare verified startup PMU hotspots between VFS4 and world loading."""
import argparse
from collections import Counter, defaultdict
import csv
import io
import json
from pathlib import Path
import subprocess

if __package__:
    from . import boot_jit
else:
    import boot_jit


# Reuse the JIT query's event and thread role definitions so the denominators
# match. Emit module basenames only, without PCs or complete paths.
MODULE_SQL = boot_jit.LEAF_SQL + """
SELECT event,role,replace(module, char(92), '/') AS path,count(*) AS n
FROM samples WHERE category='named'
GROUP BY event,role,path ORDER BY event,role,path
"""
STATE_SQL = """
SELECT state,sum(dur) AS n
FROM thread_state JOIN thread USING(utid) JOIN process USING(upid)
WHERE process.pid=__PID__ AND tid=process.pid AND dur>0
GROUP BY state ORDER BY state
"""


def query(processor, trace, pid, sql):
    result = subprocess.run(
        [str(processor.resolve()), "query", "--no-agent", "--format", "csv",
         str(trace.resolve()), sql.replace("__PID__", str(pid))],
        capture_output=True, text=True, timeout=45, check=True,
    )
    return list(csv.DictReader(io.StringIO(result.stdout)))


def classify(item, start_observed_age):
    if item["age_s"][1] >= start_observed_age:
        return None
    if item["phase"] == "vfs4":
        return "vfs4"
    if item["phase"] in {"post_vfs4", "post_vfs4_menu_unconfirmed"}:
        return "world_loading"
    return None


def summarize(windows, limit):
    totals = Counter()
    counts = defaultdict(Counter)
    support = defaultdict(Counter)
    states = defaultdict(Counter)
    selected = defaultdict(list)
    for stage, item, modules, scheduler in windows:
        selected[stage].append({"trace": item["trace"], "age_s": item["age_s"]})
        states[stage].update({row["state"]: int(row["n"]) for row in scheduler})
        native = defaultdict(Counter)
        for row in modules:
            basename = row["path"].rsplit("/", 1)[-1] or "(unnamed module)"
            native[row["event"], row["role"]][basename] += int(row["n"])
        for sample in item["samples"]:
            stream = sample["event"], sample["role"]
            key = stage, *stream
            totals[key] += sample["total"]
            for kind, values in (
                ("leaf", {name: sample[name] for name in ("fex_buffer", "named", "anonymous", "missing")}),
                ("ir", sample["ir"]),
                ("top8_ir", sample["top8_ir"]),
                ("module", native[stream]),
            ):
                counts[key, kind].update(values)
                support[key, kind].update(name for name, count in values.items() if count)

    output = {}
    for stage in ("vfs4", "world_loading"):
        streams = []
        for key, total in sorted(totals.items()):
            if key[0] != stage:
                continue
            event, role = key[1:]
            stream = {"event": event, "role": role, "total_samples": total}
            for kind in ("leaf", "ir", "top8_ir", "module"):
                ranked = sorted(counts[key, kind].items(), key=lambda pair: (-pair[1], pair[0]))
                if kind != "leaf":
                    ranked = ranked[:limit]
                stream[kind] = [
                    {"name": name, "samples": n, "share_pct": round(100 * n / total, 2),
                     "windows": support[key, kind][name]} for name, n in ranked
                ]
            streams.append(stream)
        output[stage] = {"windows": selected[stage], "main_thread_state_ns": dict(states[stage]),
                         "streams": streams}
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace-processor", type=Path, required=True)
    parser.add_argument("--ir", type=Path, required=True, help="oryon-ir archive from this launch")
    parser.add_argument("--marks", type=Path, required=True, help="Same-run Start observation")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("boot", type=Path)
    parser.add_argument("watch", type=Path)
    parser.add_argument("traces", type=Path, nargs="+")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    try:
        record = boot_jit.boot.load_json(args.boot)
        run = boot_jit.stages.read_run(record, boot_jit.boot.PICO)
        marks = boot_jit.stages.read_marks(boot_jit.boot.load_json(args.marks), record)
        start = marks.get("start_confirmed")
        if run.process_created is None or start is None or start.earliest_ns <= run.process_created.latest_ns:
            raise ValueError("Need process creation and a later same-run Start observation")
        start_observed_age = (start.earliest_ns - run.process_created.earliest_ns) / boot_jit.profile.S
        watch = args.watch.read_text(encoding="ascii")
        operations = boot_jit.boot_ir.Operations(args.ir)
        previous_end = -1
        windows = []
        excluded = []
        for trace in args.traces:
            item = boot_jit.analyze(args.trace_processor, trace, record, watch, operations=operations)
            if item["age_s"][0] <= previous_end:
                raise ValueError("Supply disjoint traces in chronological order")
            previous_end = item["age_s"][1]
            stage = classify(item, start_observed_age)
            if stage is None:
                excluded.append({"trace": trace.name, "age_s": item["age_s"], "phase": item["phase"]})
                continue
            modules = query(args.trace_processor, trace, record["pid"], MODULE_SQL)
            scheduler = query(args.trace_processor, trace, record["pid"], STATE_SQL)
            windows.append((stage, item, modules, scheduler))
        report = summarize(windows, args.limit)
        print(json.dumps({"stages": report, "excluded": excluded}, indent=2))
        return 0 if all(stage["windows"] for stage in report.values()) else 1
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
