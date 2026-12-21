#!/usr/bin/env python3
"""Summarize a completed private D3D12 probe run and matching vkd3d CSVs."""
import argparse
import csv
import json
import re
from pathlib import Path

import window_wsi


def record(log, prefix):
    rows = [line for line in log.splitlines() if line.startswith(prefix)]
    if len(rows) != 1:
        raise ValueError(f"expected one {prefix!r} line, found {len(rows)}")
    return dict(part.split("=", 1) for part in rows[0].split() if "=" in part)


def report(logfile, present):
    log = logfile.read_text(errors="replace")
    init = record(log, "wsi-probe pid=")
    phase = record(log, "wsi-probe phase=steady ")
    if record(log, "wsi-probe result=")["result"] != "0x00000000":
        raise ValueError("probe did not exit normally")
    suffix = re.fullmatch(r"window-present-(\d+-\d+-\d+)\.csv", present.name)
    if not suffix or suffix[1].split("-")[0] != phase["pid"] or phase["pid"] != init["pid"]:
        raise ValueError("probe and CSV Wine PID differ")
    first, last, count = (int(phase[k]) for k in ("first_request", "last_request", "present_s_ok"))
    start, end = (int(phase[k]) for k in ("qpc_start_ns", "qpc_end_ns"))
    if first <= 0 or count < 2 or last-first+1 != count or end-start < int(init["sample_s"])*10**9:
        raise ValueError("inconsistent steady phase")
    stamps = []
    with present.open(newline="") as file:
        for row in csv.DictReader(file):
            seq = int(row["present_count"])
            if first <= seq <= last:
                if seq != first+len(stamps) or [int(row[k]) for k in ("width","height","buffer_width","buffer_height")] != [1920,1080,1920,1080]:
                    raise ValueError("non-contiguous requests or unexpected surface size")
                t = int(row["timestamp_ns"])
                if stamps and t <= stamps[-1]:
                    raise ValueError("non-increasing WSI timestamps")
                stamps.append(t)
    if len(stamps) != count or stamps[0] < start:
        raise ValueError("WSI evidence does not cover the same process/steady requests")
    periods = [b-a for a,b in zip(stamps,stamps[1:])]
    tail_count = (len(periods)+3)//4
    wsi = present.with_name("window-wsi-"+suffix[1]+".csv")
    with wsi.open("r",encoding="ascii",newline="") as file:
        steady_rows = ((role,row) for role,row in window_wsi.read(file)
                       if first <= row["first_request"] and row["last_request"] <= last)
        lanes = window_wsi.summarize(steady_rows,start,end)
    if lanes["queue"]["successful_present"] != lanes["queue"]["requests"]:
        raise ValueError("unsuccessful queue submissions in steady WSI bins")
    return {"wine_pid":int(phase["pid"]),"requested_sync":int(init["sync"]),
            "first_request":first,"last_request":last,"steady_successes":count,
            "wsi_avg_fps":len(periods)*1e9/sum(periods),
            "wsi_slowest_quarter_fps":tail_count*1e9/sum(sorted(periods,reverse=True)[:tail_count]),
            "allocator_wait_calls":int(phase["allocator_wait_calls"]),"allocator_wait_ns":int(phase["allocator_wait_ns"]),
            "roles":lanes}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log",type=Path)
    parser.add_argument("present_csv",type=Path,help="matching window-wsi CSV must be in the same directory")
    args = parser.parse_args()
    try:
        print(json.dumps(report(args.log,args.present_csv),indent=2,allow_nan=False))
    except (OSError,ValueError,KeyError,csv.Error) as error:
        parser.exit(1,f"check-wsi-probe: {error}\n")
