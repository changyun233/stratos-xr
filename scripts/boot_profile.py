#!/usr/bin/env python3
"""Validate saved Perfetto startup samples and their BOOTTIME coverage."""

import argparse
import csv
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

if __package__:
    from . import boot_compare as boot, boot_stages as stages, window_pressure as pressure, boot_bionic
else:
    import boot_compare as boot, boot_stages as stages, window_pressure as pressure, boot_bionic

S = stages.SECOND
EVENTS = {0: "other", 1: "cpu_clock", 2: "cycles", 3: "instructions", 4: "cache_misses", 5: "branch_misses"}

# Return one numeric-only JSON object from one load. Never select names of
# frames, processes, modules, arguments, or addresses from the input trace.
QUERY = """
WITH target AS (
  SELECT t.utid, p.pid AS owner
  FROM thread t LEFT JOIN process p USING(upid) WHERE t.tid = __PID__
), leaf AS (
  SELECT s.ts, s.cpu, s.perf_session_id AS sid,
         CASE WHEN m.end > m.start AND f.rel_pc >= 0 THEN 1 ELSE 0 END AS mapped,
         CASE WHEN s.unwind_error IS NULL THEN 1 ELSE 0 END AS complete
  FROM perf_sample s JOIN target USING(utid)
  LEFT JOIN stack_profile_callsite c ON c.id = s.callsite_id
  LEFT JOIN stack_profile_frame f ON f.id = c.frame_id
  LEFT JOIN stack_profile_mapping m ON m.id = f.mapping
), sequenced AS (
  SELECT *, lag(ts) OVER (PARTITION BY sid ORDER BY ts) AS previous_ts FROM leaf
), sessions AS (
  SELECT sid, count(*) AS samples, sum(mapped) AS mapped, sum(mapped*complete) AS complete,
         min(ts) AS first_ns, max(ts) AS last_ns, max(ts-previous_ts) AS max_gap_ns,
         min(CASE WHEN mapped=1 THEN ts END) AS mapped_first_ns,
         max(CASE WHEN mapped=1 THEN ts END) AS mapped_last_ns,
         json_group_array(DISTINCT cpu) FILTER (WHERE cpu IS NOT NULL) AS cpu_ids,
         count(DISTINCT CASE WHEN mapped=1 THEN (ts-trace_start())/1000000000 END) AS seconds_seen
  FROM sequenced GROUP BY sid
), perf AS (
  SELECT t.perf_session_id AS sid,
         CASE t.name WHEN 'cpu-clock' THEN 1 WHEN 'cpu-cycles' THEN 2 WHEN 'instructions' THEN 3
              WHEN 'cache-misses' THEN 4 WHEN 'branch-misses' THEN 5 ELSE 0 END AS event,
         t.is_timebase AS timebase, c.ts, c.value, t.cpu, t.utid
  FROM perf_counter_track t JOIN counter c ON c.track_id=t.id
), perf_groups AS (
  SELECT sid,event,timebase,
         CASE WHEN utid IS NOT NULL AND utid IN (SELECT utid FROM target) THEN 2
              WHEN utid IS NOT NULL THEN 3 WHEN cpu IS NOT NULL THEN 1 ELSE 0 END AS scope,
         count(*) AS points, sum(CASE WHEN value > 0 THEN 1 ELSE 0 END) AS positive_points,
         min(ts) AS first_ns,max(ts) AS last_ns,count(DISTINCT cpu) AS cpus
  FROM perf GROUP BY sid,event,timebase,scope
), usable_timebases AS (
  SELECT DISTINCT sid,event FROM perf_groups WHERE timebase=1 AND positive_points>0 AND event IN (2,3)
), hardware_pairs AS (
  SELECT c.sid AS cycles_sid, i.sid AS instructions_sid,
         max(cs.mapped_first_ns, ins.mapped_first_ns) AS first_ns,
         min(cs.mapped_last_ns, ins.mapped_last_ns) AS last_ns
  FROM usable_timebases c JOIN usable_timebases i ON c.event=2 AND i.event=3 AND c.sid!=i.sid
  JOIN sessions cs ON cs.sid=c.sid JOIN sessions ins ON ins.sid=i.sid
), supported_pairs AS (
  SELECT p.cycles_sid,p.instructions_sid,p.first_ns,p.last_ns,
         sum(CASE WHEN l.sid=p.cycles_sid THEN 1 ELSE 0 END) AS cycles_mapped,
         sum(CASE WHEN l.sid=p.instructions_sid THEN 1 ELSE 0 END) AS instructions_mapped,
         sum(CASE WHEN l.sid=p.cycles_sid AND l.complete=1 THEN 1 ELSE 0 END) AS cycles_complete,
         sum(CASE WHEN l.sid=p.instructions_sid AND l.complete=1 THEN 1 ELSE 0 END) AS instructions_complete
  FROM hardware_pairs p JOIN leaf l ON l.mapped=1 AND l.ts BETWEEN p.first_ns AND p.last_ns
       AND l.sid IN (p.cycles_sid,p.instructions_sid)
  WHERE p.last_ns>p.first_ns GROUP BY p.cycles_sid,p.instructions_sid,p.first_ns,p.last_ns
), boot_clock AS (
  SELECT count(DISTINCT snapshot_id) AS snapshots, min(ts-clock_value) AS lo, max(ts-clock_value) AS hi
  FROM clock_snapshot WHERE clock_name='BOOTTIME'
), running AS (
  SELECT count(*) AS rows, min(ts) AS first_ns,max(ts+dur) AS last_ns,sum(dur) AS running_ns,
         json_group_array(DISTINCT cpu) FILTER (WHERE cpu IS NOT NULL) AS cpu_ids
  FROM sched JOIN target USING(utid) WHERE dur>0
), frequency AS (
  SELECT cpu,count(*) AS points,min(c.ts) AS first_ns,max(c.ts) AS last_ns
  FROM cpu_counter_track t JOIN counter c ON c.track_id=t.id WHERE t.name='cpufreq' GROUP BY cpu
), freq_points AS (
  SELECT t.cpu,c.ts,CASE WHEN min(c.value)=max(c.value) THEN min(c.value) END AS khz
  FROM cpu_counter_track t JOIN counter c ON c.track_id=t.id
  WHERE t.name='cpufreq' GROUP BY t.cpu,c.ts
), freq_spans AS (
  SELECT cpu,ts,khz,lead(ts) OVER (PARTITION BY cpu ORDER BY ts) AS end_ts FROM freq_points
), main_freq AS (
  SELECT f.khz,min(s.ts+s.dur,f.end_ts)-max(s.ts,f.ts) AS span_ns
  FROM sched s JOIN target USING(utid)
  JOIN freq_spans f ON f.cpu=s.cpu AND f.ts<s.ts+s.dur AND f.end_ts>s.ts
  WHERE s.dur>0 AND f.khz>0
)
SELECT hex(json_object(
  'trace_start_ns',trace_start(),'trace_end_ns',trace_end(),
  'boot_clock',json((SELECT json_object('snapshots',snapshots,'offset_min_ns',lo,'offset_max_ns',hi) FROM boot_clock)),
  'main_matches',(SELECT count(*) FROM target),
  'main_owner_matches',(SELECT count(*) FROM target WHERE owner=__PID__),
  'main_owner_conflicts',(SELECT count(*) FROM target WHERE owner IS NOT NULL AND owner!=__PID__),
  'global_perf_samples',(SELECT count(*) FROM perf_sample),
  'global_counter_points',(SELECT count(*) FROM counter),
  'global_sched_rows',(SELECT count(*) FROM sched WHERE dur>0),
  'error_or_loss_stats',(SELECT count(*) FROM stats WHERE value>0 AND severity IN ('error','data_loss')),
  'main_sched',json((SELECT json_object('rows',rows,'first_ns',first_ns,'last_ns',last_ns,'running_ns',running_ns,
      'cpu_ids',json(cpu_ids)) FROM running)),
  'main_runnable_ns',(SELECT sum(dur) FROM thread_state JOIN target USING(utid) WHERE dur>0 AND state IN ('R','R+')),
  'main_frequency',json((SELECT json_object('covered_ns',coalesce(sum(span_ns),0),
      'weighted_khz',round(sum(1.0*khz*span_ns)/sum(span_ns))) FROM main_freq)),
  'main_sessions',json((SELECT json_group_array(json_object('session',sid,'samples',samples,'mapped_leaf_samples',mapped,
      'complete_stack_samples',complete,'first_ns',first_ns,'last_ns',last_ns,'max_gap_ns',max_gap_ns,
      'mapped_first_ns',mapped_first_ns,'mapped_last_ns',mapped_last_ns,'sample_cpus',json(cpu_ids),'seconds_seen',seconds_seen)) FROM sessions)),
  'perf_tracks',json((SELECT json_group_array(json_object('session',sid,'event',event,'timebase',timebase,'scope',scope,
      'points',points,'positive_points',positive_points,'first_ns',first_ns,'last_ns',last_ns,'cpus',cpus)) FROM perf_groups)),
  'hardware_timebase_overlaps',json((SELECT json_group_array(json_object('cycles_session',cycles_sid,'instructions_session',instructions_sid,
      'first_ns',first_ns,'last_ns',last_ns,'cycles_mapped',cycles_mapped,'instructions_mapped',instructions_mapped,
      'cycles_complete',cycles_complete,'instructions_complete',instructions_complete)) FROM supported_pairs
      WHERE cycles_mapped>0 AND instructions_mapped>0)),
  'cpu_frequency',json((SELECT json_group_array(json_object('cpu',cpu,'points',points,'first_ns',first_ns,'last_ns',last_ns)) FROM frequency))
)) AS result;
"""


def parse_query(text):
    rows = list(csv.DictReader(StringIO(text)))
    if len(rows) != 1 or set(rows[0]) != {"result"} or rows[0]["result"] is None:
        raise ValueError("unexpected numerical query result")
    result = json.loads(bytes.fromhex(rows[0]["result"]))
    if not isinstance(result, dict):
        raise ValueError("missing numerical query object")
    return result


def query(processor, trace, pid):
    if type(pid) is not int or not 0 < pid < 2**32:
        raise ValueError("a valid numeric Android game PID is required")
    done = subprocess.run([str(processor.resolve()), "query", "--no-agent", "--format", "csv",
                           str(trace.resolve()), QUERY.replace("__PID__", str(pid))],
                          capture_output=True, text=True, timeout=45)
    if done.returncode:
        raise ValueError("Perfetto could not read the trace or complete the numerical query")
    return parse_query(done.stdout)


def read_watch(text, run):
    marks, _ = stages.read_watch(text, run.process_created)
    rows, _ = pressure.table(text, ("age_s", "game_anon_MiB"))
    ages = [pressure.value(row, "age_s") for row in rows if pressure.value(row, "game_anon_MiB") is not None]
    if not ages:
        raise ValueError("watch contains no live game observations")
    safe_end = run.process_created.earliest_ns + max(0, ages[-1] * S - stages.WATCH_SLOP_NS)
    return marks, safe_end


def capture_bracket(data, boot_data, size):
    if (not isinstance(data, dict) or data.get("clock") != stages.CLOCK
            or stages.identity(data) != stages.identity(boot_data) or data.get("bytes") != size):
        raise ValueError("capture sidecar does not match game identity, clock and file size")
    before = boot.read_bounds(data.get("before"), "capture before")
    after = boot.read_bounds(data.get("after"), "capture after")
    if before.latest_ns >= after.earliest_ns:
        raise ValueError("capture BOOTTIME markers overlap or are reversed")
    return before, after


def aligned_window(data, run, marks, safe_end, capture):
    start, end = data["trace_start_ns"], data["trace_end_ns"]
    if end <= start:
        return None, "no nonempty trace time range"
    clock = data["boot_clock"]
    lo, hi = clock["offset_min_ns"], clock["offset_max_ns"]
    if clock["snapshots"] < 2 or lo is None or lo != hi:
        return None, "no consistent BOOTTIME conversion in this trace"
    start, end = start - lo, end - lo
    if start < run.process_created.latest_ns:
        return None, "trace precedes this process creation"
    if capture is not None:
        before, after = capture
        if start < before.earliest_ns or end > after.latest_ns:
            return None, "trace lies outside the same-process capture bracket"
    elif end > safe_end:
        return None, "trace end exceeds the last conservative live watch observation"
    vfs3 = marks.get("vfs3_completed", {}).get("bounds")
    vfs4 = marks.get("vfs4_completed", {}).get("bounds")
    menu = run.menu_ready
    phase = "unknown_or_transition"
    if menu and end > menu.earliest_ns:
        phase = "crosses_or_follows_menu"
    elif vfs3 and end <= vfs3["earliest_ns"]:
        phase = "pre_vfs4"
    elif vfs3 and vfs4 and start >= vfs3["latest_ns"] and end <= vfs4["earliest_ns"]:
        phase = "vfs4"
    elif vfs4 and start >= vfs4["latest_ns"]:
        phase = "post_vfs4" if menu else "post_vfs4_menu_unconfirmed"
    return ({"first_ns": start, "last_ns": end, "phase": phase, "trace_minus_boottime_ns": lo,
             "process_age_s": [(start - run.process_created.latest_ns) / S,
                               (end - run.process_created.earliest_ns) / S]}, None)


def evaluate(data, run, marks, safe_end, *, capture=None):
    window, alignment_issue = aligned_window(data, run, marks, safe_end, capture)
    issues = []
    has_data = any(data[key] for key in ("global_perf_samples", "global_counter_points", "global_sched_rows"))
    if not has_data:
        issues.append("no perf samples, counter points or scheduler intervals")
    if alignment_issue:
        issues.append(alignment_issue)
    if data["main_matches"] != 1 or data["main_owner_conflicts"]:
        issues.append("main TID is missing, ambiguous or belongs to a different process")
    if window and window["phase"] == "crosses_or_follows_menu":
        issues.append("trace is outside the confirmed startup window")
    if data["error_or_loss_stats"]:
        issues.append("Perfetto reports errors or data loss")
    scopes = {0: "unknown", 1: "per_cpu", 2: "main_thread", 3: "other_thread"}
    counter_tracks = [{**item, "event": EVENTS[item["event"]], "scope": scopes[item["scope"]]}
                      for item in data["perf_tracks"]]
    source_by_session = {}
    for item in counter_tracks:
        if item["timebase"] == 1 and item["positive_points"] > 0:
            source_by_session.setdefault(item["session"], set()).add(item["event"])
    sessions = [{**item, "timebases": sorted(source_by_session.get(item["session"], ()))}
                for item in data["main_sessions"]]
    profile = any(item["mapped_leaf_samples"] > 0 for item in sessions)
    sched = data["main_sched"]["rows"] > 0 and (data["main_sched"]["running_ns"] or 0) > 0
    if not has_data:
        quality = "metadata_only"
    elif issues:
        quality = "unverified"
    elif profile:
        quality = "profile_and_scheduler" if sched else "profile"
    elif sched:
        quality = "scheduler_only"
    else:
        quality = "no_main_profile_or_scheduler"
        issues.append("no mapped main-thread leaves or main-thread scheduling intervals")
    return {
        "quality": quality,
        "issues": issues,
        "boottime_window": window,
        "boot_clock": data["boot_clock"],
        "identity_evidence": "capture_bracket" if capture is not None else "watch_lifetime_and_numeric_tid",
        "main_owner_observed": data["main_owner_matches"] == 1,
        "trace_counts": {key: data[key] for key in ("global_perf_samples", "global_counter_points", "global_sched_rows",
                                                      "error_or_loss_stats")},
        "main_sessions": sessions,
        "main_sched": data["main_sched"] | {"runnable_ns": data["main_runnable_ns"]},
        "perf_tracks": counter_tracks,
        "cpu_frequency": data["cpu_frequency"],
        "main_frequency": data["main_frequency"],
        "hardware_timebase_overlaps": data["hardware_timebase_overlaps"] if profile and not issues else [],
        "thread_ipc": None,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path, help="pico_boot.py record")
    parser.add_argument("watch", type=Path, help="same-launch numeric watch-boot.sh log")
    parser.add_argument("traces", type=Path, nargs="+")
    parser.add_argument("--trace-processor", required=True, type=Path, help="local Perfetto v59.1 executable")
    parser.add_argument("--bionic-libc", type=Path, help="Matching device libc.so for read-path sample counts")
    args = parser.parse_args(argv)
    try:
        library = boot_bionic.load(args.bionic_libc) if args.bionic_libc else None
        processor = args.trace_processor.resolve(strict=True)
        version = subprocess.run([str(processor), "--version"], check=True, capture_output=True,
                                 text=True, timeout=10).stdout.splitlines()[0]
        if not version.startswith("Perfetto v59.1-"):
            raise ValueError("supply the local Perfetto v59.1 trace_processor executable")
        boot_data = boot.load_json(args.boot)
        run = stages.read_run(boot_data, boot.PICO)
        if run.process_created is None:
            raise ValueError("verified PICO process creation is required")
        marks, safe_end = read_watch(args.watch.read_text(encoding="ascii"), run)
    except (OSError, UnicodeError, ValueError, IndexError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    reports = []
    for trace in args.traces:
        try:
            if trace.suffix != ".pftrace" or not trace.is_file():
                raise ValueError("expected a saved local .pftrace file")
            size = trace.stat().st_size
            sidecar = trace.with_suffix(".capture.json")
            capture = capture_bracket(boot.load_json(sidecar), boot_data, size) if sidecar.is_file() else None
            result = evaluate(query(processor, trace, boot_data["pid"]), run, marks, safe_end, capture=capture)
            if library and result["quality"] in ("profile", "profile_and_scheduler"):
                result["bionic_leaves"] = boot_bionic.query(processor, trace, boot_data["pid"], library)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            result = {"quality": "unverified", "issues": [str(error)]}
            size = trace.stat().st_size if trace.is_file() else None
        reports.append({"trace": trace.name, "bytes": size, **result})
    print(json.dumps({"trace_processor": version, "traces": reports}, indent=2))
    accepted = {"profile", "profile_and_scheduler", "scheduler_only"}
    return 0 if all(item["quality"] in accepted for item in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
