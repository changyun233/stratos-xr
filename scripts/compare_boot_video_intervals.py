#!/usr/bin/env python3
"""Compare verified VFS4 video and fault observation intervals offline."""

import argparse
import json
from pathlib import Path

if __package__:
    from . import boot_compare, boot_stages, window_pressure
    from .boot_memory_watch import run_key
    from .boot_stage_pressure import read_memory
else:
    import boot_compare
    import boot_stages
    import window_pressure
    from boot_memory_watch import run_key
    from boot_stage_pressure import read_memory

SECOND = 1_000_000_000
FIELDS = ("minor_faults","major_faults","main_running_ns","main_ready_ns","swap_in_pages","swap_out_pages")


def limits(watch, created):
    marks,_ = boot_stages.read_watch(watch,created)
    first = marks.get("vfs3_completed")
    if first is None:
        raise ValueError("Missing a conservative same-run VFS3 boundary")
    start = first["bounds"]["latest_ns"]
    fourth = marks.get("vfs4_completed")
    if fourth is not None:
        stop = fourth["bounds"]["earliest_ns"]
    else:
        rows,_ = window_pressure.table(watch,("age_s","vfs_done"))
        if not rows or rows[-1]["vfs_done"] != "3":
            raise ValueError("Could not verify that observed video was within VFS4")
        age = window_pressure.value(rows[-1],"age_s")
        stop = created.earliest_ns + age*SECOND - boot_stages.WATCH_SLOP_NS
    if stop <= start:
        raise ValueError("No conservative interior VFS4 interval")
    return boot_compare.Bounds(start,stop)


def read_interval(document, key, phase):
    if document.get("run_key") != key:
        raise ValueError("Observation does not match the local launch")
    first,last = document["start_boottime_ns"],document["end_boottime_ns"]
    if (len(first)!=2 or len(last)!=2 or any(type(value) is not int for value in [*first,*last])
            or not phase.earliest_ns<=first[0]<=first[1]<last[0]<=last[1]<=phase.latest_ns):
        raise ValueError("Video observation crosses the conservative VFS4 boundary")
    return first,last


def delta_pair(samples, first, last):
    if len(samples)<2:
        return None
    a,b = samples[0],samples[-1]
    t_lo = b["first_ns"]-a["last_ns"]
    t_hi = b["last_ns"]-a["first_ns"]
    if (t_lo<=0 or abs(a["first_ns"]-first)>10*SECOND or abs(b["last_ns"]-last)>10*SECOND
            or any(z["first_ns"]-x["last_ns"]>15*SECOND for x,z in zip(samples,samples[1:]))):
        return None
    counters = {}
    for field in FIELDS:
        series = [row.get(field) for row in samples]
        counters[field] = (series[-1]-series[0] if None not in series
                           and all(b>=a for a,b in zip(series,series[1:])) else None)
    return {"samples":len(samples),"duration_ns":[t_lo,t_hi],"delta":counters}


def rate(count_bounds, span):
    return [round(count_bounds[0]*SECOND/span[1],2),round(count_bounds[1]*SECOND/span[0],2)]


def interval_summary(video, rows, first, last, phase):
    reported = video["reported_frames"]
    if type(reported) is not int or reported<=0:
        raise ValueError("No valid hardware frame increments")
    elapsed = [last[0]-first[1],last[1]-first[0]]
    rows = [row for row in rows if row["kind"]=="sample"]
    # Interior deltas can only undercount a monotonic event over the actual
    # interval. The outer bracketing pair can only overcount. Do not interpolate.
    inner = [r for r in rows if first[1]<=r["first_ns"]<=r["last_ns"]<=last[0]]
    previous = [i for i,r in enumerate(rows)
                if phase.earliest_ns<=r["first_ns"]<=r["last_ns"]<=first[0]]
    following = [i for i,r in enumerate(rows)
                 if last[1]<=r["first_ns"]<=r["last_ns"]<=phase.latest_ns]
    outer = rows[previous[-1]:following[0]+1] if previous and following else []
    inside = delta_pair(inner,first[1],last[0])
    outside = delta_pair(outer,first[0],last[1])
    rates = {}
    for field in FIELDS:
        minimum = inside["delta"][field] if inside and inside["delta"][field] is not None else None
        maximum = outside["delta"][field] if outside and outside["delta"][field] is not None else None
        rates[field] = rate([minimum,maximum],elapsed) if minimum is not None and maximum is not None else None
    return {
        "video_observation_ns":elapsed, "reported_frames":reported,
        "reported_frames_per_second":rate([reported,reported],elapsed),
        "relative_log_report_span_ns":video["log_report_span_ns"],
        "observed_decoder_restarts":video["observed_restarts"],
        "inner_samples":inside, "outer_samples":outside, "rate_bounds":rates,
    }


def separate_roles(role_file, key, phase, video_last):
    if not role_file.is_file():
        return None
    roles = boot_compare.load_json(role_file)
    if roles.get("run_key")!=key:
        raise ValueError("Role snapshot does not match the local launch")
    a,b = roles["sample_boottime_ns"]
    if not phase.earliest_ns<=a[0]<=a[1]<b[0]<=b[1]<=phase.latest_ns or a[0]<video_last:
        raise ValueError("Role snapshot crossed the phase or overlapped video observation")
    return {key:roles[key] for key in ("elapsed_ns","role_deltas","unmatched","unassigned_fault_bounds")}


def run(directory):
    record = boot_compare.load_json(directory/"boot.json")
    created = boot_stages.read_run(record,boot_compare.PICO).process_created
    if created is None:
        raise ValueError("Missing verified game creation")
    key = run_key(record)
    phase = limits((directory/"watch").read_text(encoding="ascii"),created)
    report = boot_compare.load_json(directory/"video-frame-interval.json")
    first,last = read_interval(report,key,phase)
    stream = read_memory(directory/"memory.jsonl",record)
    result = interval_summary(report,stream,first,last,phase)
    result["separate_thread_role_snapshot"] = separate_roles(directory/"thread-faults-vfs4.json",key,phase,last[1])
    return record["build_id"],result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock",type=Path)
    parser.add_argument("mf_pool",type=Path)
    args = parser.parse_args()
    try:
        stock,reference = run(args.stock)
        pool,candidate = run(args.mf_pool)
        if stock!=pool or args.stock.resolve()==args.mf_pool.resolve():
            raise ValueError("Comparison requires two separate launches of the same build")
        print(json.dumps({"stock":reference,"mf_pool":candidate},indent=2))
    except (OSError,ValueError,KeyError,TypeError):
        parser.error("Could not match both verified VFS4 intervals and their observations")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
