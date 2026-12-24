#!/usr/bin/env python3
"""Count verified main-thread wake associations in saved startup windows."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

if __package__:
    from .boot_stage_hotspots import boot_jit, classify, query
    from .record_boot_profile import COMPONENTS_BY_NAME, PUBLIC_COMPONENTS
else:
    from boot_stage_hotspots import boot_jit, classify, query
    from record_boot_profile import COMPONENTS_BY_NAME, PUBLIC_COMPONENTS


LEGACY_SELECTOR = "SELECT 0 AS verified_only"
EMPTY_VERIFIED_ROLES = "SELECT NULL AS pid,NULL AS role WHERE 0"


# sched_waking's Linux trace flags encode hardirq at bit 3 and softirq at bit 4.
# Use raw flags only with exactly one matching event and a consistent context.
# Emit fixed labels and counters, never timestamps, addresses, IDs or raw names.
WAKER_SQL = """
WITH RECURSIVE target AS (
  SELECT t.utid, t.upid
  FROM thread t JOIN process p USING(upid)
  WHERE t.tid=__PID__ AND p.pid=__PID__
), main_sched AS (
  SELECT ts,dur,ucpu FROM sched JOIN target USING(utid)
), sequence AS MATERIALIZED (
  SELECT s.id,s.ts,s.dur,s.state,t.upid,
         lag(s.state) OVER seq AS prior_state,
         lag(s.ts) OVER seq AS prior_ts,
         lag(s.dur) OVER seq AS prior_dur,
         lag(s.ucpu) OVER seq AS prior_cpu,
         lag(s.ts+s.dur) OVER seq AS prior_end,
         lead(s.ts) OVER seq AS r_ts, lead(s.dur) OVER seq AS r_dur,
         lead(s.ucpu) OVER seq AS next_cpu,
         lead(s.state) OVER seq AS r_state, lead(s.waker_utid) OVER seq AS w_utid,
         lead(s.waker_id) OVER seq AS w_state_id,
         lead(s.irq_context) OVER seq AS irq,
         lead(s.ts,2) OVER seq AS run_ts, lead(s.dur,2) OVER seq AS run_dur,
         lead(s.state,2) OVER seq AS run_state, lead(s.ucpu,2) OVER seq AS run_cpu
  FROM thread_state s JOIN target t USING(utid)
  WINDOW seq AS (ORDER BY s.ts,s.id)
), waking AS (
  SELECT e.ts,count(*) AS n,min(e.common_flags) AS flags,min(e.utid) AS event_waker
  FROM ftrace_event e JOIN args a USING(arg_set_id)
  WHERE e.name='sched_waking' AND a.key='pid' AND a.int_value=__PID__
  GROUP BY e.ts
), closures AS (
  SELECT m.*, f.n AS raw_wakes, f.flags, f.event_waker,
         ws.utid AS state_waker, ws.state AS w_state, ws.ts AS w_ts, ws.dur AS w_dur,
         w.upid AS w_upid, w.name AS w_name,
         CASE
           WHEN m.prior_state IS NULL OR m.ts<=trace_start() OR m.dur<0
             OR m.ts+m.dur>=trace_end() OR m.r_state IS NULL THEN 'window_boundary'
           WHEN m.r_ts!=m.ts+m.dur THEN 'state_gap'
           WHEN m.r_state='Running' THEN 'direct_running'
           WHEN m.r_state!='R' THEN 'non_runnable_successor'
           WHEN m.r_dur<0 OR m.run_state IS NULL
             OR (m.run_state='Running' AND m.run_dur<0) THEN 'window_boundary'
           WHEN m.run_ts!=m.r_ts+m.r_dur OR m.run_state!='Running' THEN 'state_gap'
           WHEN m.run_ts+m.run_dur>trace_end() THEN 'window_boundary'
           WHEN (SELECT count(*) FROM main_sched
                 WHERE ts=m.run_ts AND dur=m.run_dur AND ucpu=m.run_cpu)!=1 THEN 'unmatched_sched'
           ELSE 'closed'
         END AS closure
  FROM sequence m
  LEFT JOIN waking f ON f.ts=m.r_ts
  LEFT JOIN thread_state ws ON ws.id=m.w_state_id
  LEFT JOIN thread w ON w.utid=m.w_utid
  WHERE m.state='S' AND m.dur!=0
), roles AS MATERIALIZED (
  SELECT id,ts,r_ts,w_utid,closure,dur,
         CASE WHEN closure='closed' THEN r_dur ELSE 0 END AS ready_ns,
         CASE
           WHEN closure!='closed' THEN 'unattributed'
           WHEN irq=1 AND raw_wakes=1 AND flags & 8 THEN 'hardirq'
           WHEN irq=1 AND raw_wakes=1 AND flags & 16 THEN 'softirq'
           WHEN irq=1 THEN 'interrupt_context_unknown'
           WHEN irq IS NOT 0 OR raw_wakes IS NOT 1 OR flags IS NULL OR flags & 24
             THEN 'unknown_wake_context'
           WHEN w_utid IS NULL OR event_waker IS NOT w_utid OR state_waker IS NOT w_utid
             OR w_state IS NOT 'Running' OR w_ts>r_ts OR (w_dur>=0 AND w_ts+w_dur<=r_ts)
             THEN 'unknown_waker'
           WHEN w_upid=upid AND w_name GLOB 'ACE: WorkerThr*' THEN 'worker'
           WHEN w_upid=upid AND w_name GLOB 'ACE: LongWorke*' THEN 'long_worker'
           WHEN w_upid=upid AND w_name GLOB 'ACE: Render*' THEN 'render'
           WHEN w_upid=upid AND w_name GLOB 'ACE: InputPlat*' THEN 'input'
           WHEN w_upid=upid THEN 'game_other'
           WHEN w_name='wineserver' THEN 'wineserver'
           WHEN w_upid IS NULL THEN 'owner_unknown'
           ELSE 'external_thread'
         END AS role
  FROM closures
), worker_sleeps AS (
  SELECT id,ts,r_ts,w_utid FROM roles WHERE role='worker'
), worker_states AS (
  SELECT utid,ts,ts+dur AS end_ts,
         CASE WHEN state='Running' THEN 'running'
              WHEN state IN ('R','R+') THEN 'runnable'
              WHEN state='S' THEN 'sleeping'
              WHEN state IS NULL THEN 'unknown'
              ELSE 'other' END AS state
  FROM thread_state
  WHERE dur>0 AND utid IN (SELECT DISTINCT w_utid FROM worker_sleeps)
), worker_overlap AS MATERIALIZED (
  SELECT e.id,max(e.ts,w.ts) AS begin_ns,min(e.r_ts,w.end_ts) AS end_ns,w.state
  FROM worker_sleeps e JOIN worker_states w
    ON w.utid=e.w_utid AND w.ts<e.r_ts AND w.end_ts>e.ts
), ready_after_run AS MATERIALIZED (
  SELECT id,ts,ts+dur AS end_ns,upid,state,prior_cpu,next_cpu,
         (SELECT count(*) FROM main_sched
          WHERE ts=prior_ts AND dur=prior_dur AND ucpu=prior_cpu)=1 AS prior_verified,
         r_state='Running' AND r_ts=ts+dur AND r_dur>0 AND
           (SELECT count(*) FROM main_sched
            WHERE ts=r_ts AND dur=r_dur AND ucpu=next_cpu)=1 AS next_verified
  FROM sequence
  WHERE state IN ('R','R+') AND dur>0 AND prior_state='Running' AND prior_end=ts
), tile_size AS (SELECT 50000000 AS ns),
-- Tile the CPU interval join to avoid scanning every switch on a busy core
-- for every ready episode. Clip again at tile boundaries before merging.
ready_tiles(id,tile,last_tile) AS (
  SELECT id,ts/ns,(end_ns-1)/ns FROM ready_after_run,tile_size WHERE prior_verified
  UNION ALL
  SELECT id,tile+1,last_tile FROM ready_tiles WHERE tile<last_tile
), cpu_tiles(ts,end_ns,ucpu,utid,tile,last_tile) AS MATERIALIZED (
  SELECT ts,ts+dur,ucpu,utid,ts/ns,(ts+dur-1)/ns FROM sched,tile_size
  WHERE dur>0 AND ucpu IN (SELECT DISTINCT prior_cpu FROM ready_after_run WHERE prior_verified)
  UNION ALL
  SELECT ts,end_ns,ucpu,utid,tile+1,last_tile FROM cpu_tiles WHERE tile<last_tile
), process_identity AS (
  SELECT p.upid,p.pid,count(*) OVER (PARTITION BY p.pid) AS trace_owners,
         coalesce(nullif(lower(p.name),''),
            CASE WHEN count(leader.utid)=1 THEN min(lower(leader.name)) END) AS public_name
  FROM process p LEFT JOIN thread leader ON leader.upid=p.upid AND leader.tid=p.pid
  GROUP BY p.upid
), capture_mode AS (
  SELECT 0 AS verified_only
), verified_roles(pid,role) AS (
  SELECT NULL AS pid,NULL AS role WHERE 0
), legacy_public_names(name,role) AS (
  VALUES __LEGACY_PUBLIC_NAMES__
), external_roles AS (
  SELECT i.upid,CASE WHEN m.verified_only THEN v.role ELSE n.role END AS role
  FROM process_identity i CROSS JOIN capture_mode m
  LEFT JOIN verified_roles v ON i.pid=v.pid AND i.trace_owners=1
  LEFT JOIN legacy_public_names n ON i.public_name=n.name
), cpu_overlap AS MATERIALIZED (
  SELECT e.id,max(e.ts,c.ts,c.tile*ns) AS begin_ns,min(e.end_ns,c.end_ns,(c.tile+1)*ns) AS end_ns,
         CASE WHEN t.tid=0 THEN 'idle'
              WHEN t.upid=e.upid AND t.name GLOB 'ACE: WorkerThr*' THEN 'worker'
              WHEN t.upid=e.upid THEN 'game_other'
              WHEN t.name='wineserver' THEN 'wineserver'
              WHEN t.utid IS NULL THEN 'unknown'
              WHEN t.upid IS NULL THEN 'owner_unknown'
              ELSE coalesce(x.role,'external_unknown') END AS state
  FROM ready_tiles r JOIN ready_after_run e USING(id)
  JOIN cpu_tiles c ON c.tile=r.tile AND c.ucpu=e.prior_cpu AND c.ts<e.end_ns AND c.end_ns>e.ts
  LEFT JOIN thread t USING(utid)
  LEFT JOIN external_roles x ON x.upid=t.upid
  CROSS JOIN tile_size
), coverage AS MATERIALIZED (
  SELECT * FROM worker_overlap
  UNION ALL SELECT * FROM cpu_overlap
), edges AS (
  SELECT id,ts AS ts FROM worker_sleeps
  UNION SELECT id,r_ts FROM worker_sleeps
  UNION SELECT id,ts FROM ready_after_run
  UNION SELECT id,end_ns FROM ready_after_run
  UNION SELECT id,begin_ns FROM coverage
  UNION SELECT id,end_ns FROM coverage
), spans AS (
  SELECT id,ts,lead(ts) OVER (PARTITION BY id ORDER BY ts) AS end_ts FROM edges
), span_roles AS (
  SELECT s.id,s.ts,s.end_ts,
         CASE WHEN count(w.state)=1 THEN min(w.state) ELSE 'unknown' END AS state
  FROM spans s LEFT JOIN coverage w
    ON s.id=w.id AND w.begin_ns<=s.ts AND w.end_ns>=s.end_ts
  WHERE s.end_ts>s.ts
  GROUP BY s.id,s.ts,s.end_ts
)
SELECT 'wake' AS kind,closure,role,count(*) AS events,
       sum(max(dur,0)) AS duration_ns,sum(ready_ns) AS wake_ready_ns
FROM roles GROUP BY closure,role
UNION ALL
SELECT 'state','', CASE WHEN state IN ('S','Running','R','R+','D','DK','I','T','t','X','Z','P','W')
                  THEN state ELSE 'other' END,
       count(*),sum(dur),0
FROM sequence WHERE dur>0 GROUP BY 3
UNION ALL
SELECT 'ready_predecessor',state,
       CASE WHEN prior_end IS NOT ts THEN 'unknown'
            WHEN prior_state IN ('Running','S') THEN prior_state
            WHEN prior_state IN ('D','DK') THEN 'D'
            ELSE 'other' END,
       count(*),sum(dur),0
FROM sequence WHERE dur>0 AND state IN ('R','R+') GROUP BY 2,3
UNION ALL
SELECT 'worker_overlap','',s.state,count(*),sum(s.end_ts-s.ts),0
FROM span_roles s JOIN worker_sleeps USING(id) GROUP BY 3
UNION ALL
SELECT 'old_cpu_occupancy',r.state,
       CASE WHEN s.state GLOB 'external_*' THEN 'external_thread' ELSE s.state END,
       count(*),sum(s.end_ts-s.ts),0
FROM span_roles s JOIN ready_after_run r USING(id) GROUP BY 2,3
UNION ALL
SELECT 'external_occupancy',r.state,s.state,count(*),sum(s.end_ts-s.ts),0
FROM span_roles s JOIN ready_after_run r USING(id) WHERE s.state GLOB 'external_*' GROUP BY 2,3
UNION ALL
SELECT 'resume_cpu',state,
       CASE WHEN NOT (prior_verified AND next_verified) OR next_verified IS NULL THEN 'unknown'
            WHEN prior_cpu=next_cpu THEN 'same_cpu'
            ELSE 'migrated' END,
       count(*),sum(end_ns-ts),0
FROM ready_after_run GROUP BY 2,3
ORDER BY 1,2,3
""".replace("__LEGACY_PUBLIC_NAMES__", ", ".join(
    f"('{name}','{role}')" for name, role in COMPONENTS_BY_NAME.items()
))

STAGES = ("vfs4", "world_loading")


def role_query(trace, metadata):
    if "public_component_roles" not in metadata:
        return WAKER_SQL
    # An opted-in capture with unusable metadata stays unknown. Legacy name-only
    # attribution is reserved for captures made before enabling the option.
    sql = WAKER_SQL.replace(LEGACY_SELECTOR, "SELECT 1 AS verified_only")
    data = metadata["public_component_roles"]
    if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
            or not isinstance(data.get("roles"), list) or len(data["roles"]) > len(COMPONENTS_BY_NAME)):
        return sql
    rows = {}
    for row in data["roles"]:
        if not isinstance(row, dict) or set(row) != {"pid", "role"}:
            return sql
        pid, role = row["pid"], row["role"]
        if (type(pid) is not int or not 0 < pid < 2**31 or pid == metadata.get("pid")
                or pid in rows or not isinstance(role, str) or role not in PUBLIC_COMPONENTS):
            return sql
        rows[pid] = role
    if not rows:
        return sql
    with trace.open("rb") as trace_file:
        if data.get("trace_sha256") != hashlib.file_digest(trace_file, "sha256").hexdigest():
            return sql
    # Both inputs are validated against an integer range or a fixed role enum.
    return sql.replace(EMPTY_VERIFIED_ROLES, "VALUES " + ", ".join(
        f"({pid},'{role}')" for pid, role in rows.items()
    ))


def summarize(windows):
    stages = (*STAGES, "post_vfs4_censored") if any(stage == "post_vfs4_censored" for stage,*_ in windows) else STAGES
    report = {stage: {"windows": [], "state_ns": {}, "wake_associations": [],
                      "ready_predecessor_ns": {}, "worker_overlap_ns": {},
                      "old_cpu_occupancy_ns": {}, "external_occupancy_ns": {}, "resume_cpu_ns": {},
                      "worker_overlap_by_window_ns": {}} for stage in stages}
    totals = {stage: Counter() for stage in stages}
    for stage, trace, rows in windows:
        report[stage]["windows"].append(trace)
        for row in rows:
            key = row["kind"], row["closure"], row["role"]
            if row["kind"] == "worker_overlap":
                report[stage]["worker_overlap_by_window_ns"].setdefault(trace, {})[row["role"]] = int(
                    row["duration_ns"]
                )
            for field in ("events", "duration_ns", "wake_ready_ns"):
                totals[stage][(*key, field)] += int(row[field])
        worker_sleep_ns = sum(int(row["duration_ns"]) for row in rows
                              if row["kind"] == "wake" and row["role"] == "worker")
        if sum(report[stage]["worker_overlap_by_window_ns"].get(trace, {}).values()) != worker_sleep_ns:
            raise ValueError("Worker-state overlaps do not account for verified worker-associated sleep")
    for stage, values in totals.items():
        for kind, closure, role, field in sorted(values):
            if kind == "state" and field == "duration_ns":
                report[stage]["state_ns"][role] = values[kind, closure, role, field]
            elif kind in ("ready_predecessor", "old_cpu_occupancy", "external_occupancy", "resume_cpu"
                          ) and field == "duration_ns":
                report[stage][kind + "_ns"].setdefault(closure, {})[role] = values[
                    kind, closure, role, field
                ]
            elif kind == "worker_overlap" and field == "duration_ns":
                report[stage]["worker_overlap_ns"][role] = values[kind, closure, role, field]
            elif kind == "wake" and field == "events":
                report[stage]["wake_associations"].append({
                    "closure": closure, "role": role, "events": values[kind, closure, role, field],
                    "sleep_ns": values[kind, closure, role, "duration_ns"],
                    "wake_ready_ns": values[kind, closure, role, "wake_ready_ns"],
                })
        for state in ("R", "R+"):
            prior_running = values["ready_predecessor", state, "Running", "duration_ns"]
            for kind in ("old_cpu_occupancy_ns", "resume_cpu_ns"):
                if sum(report[stage][kind].get(state, {}).values()) != prior_running:
                    raise ValueError("Prior CPU accounting does not cover post-running ready intervals")
            external = values["old_cpu_occupancy", state, "external_thread", "duration_ns"]
            if sum(report[stage]["external_occupancy_ns"].get(state, {}).values()) != external:
                raise ValueError("External process classes do not cover the external occupancy")
    return report


def add_window_args(parser):
    parser.add_argument("--trace-processor", required=True, type=Path)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--ir", type=Path, help="verify this launch's oryon-ir archive")
    sources.add_argument("--scheduler-only", action="store_true", help="audit verified scheduler windows without IR")
    parser.add_argument("--marks", type=Path, help="same-run Start marks")
    parser.add_argument("--right-censored", action="store_true",
                        help="allow a run stopped before the menu; label post-VFS4 windows without Start separately")
    parser.add_argument("--censor-age-s", type=boot_jit.profile.pressure.seconds_ns,
                        help="conservative upper age for retained diagnostics in a right-censored run")
    parser.add_argument("boot", type=Path)
    parser.add_argument("watch", type=Path)
    parser.add_argument("traces", nargs="+", type=Path)


def verified_windows(args, record, watch):
    run = boot_jit.stages.read_run(record, boot_jit.boot.PICO)
    marks = boot_jit.stages.read_marks(boot_jit.boot.load_json(args.marks), record) if args.marks else {}
    start = marks.get("start_confirmed")
    censored = getattr(args, "right_censored", False)
    cutoff = getattr(args, "censor_age_s", None)
    if (run.process_created is None or (censored and run.menu_ready is not None)
            or (start is None and not censored)
            or (start is not None and start.earliest_ns <= run.process_created.latest_ns)):
        raise ValueError("Need process creation and a later same-run Start observation")
    if cutoff is not None and not censored:
        raise ValueError("Explicit cutoff requires right-censored analysis")
    start_age = (start.earliest_ns - run.process_created.earliest_ns) / boot_jit.profile.S if start else float("inf")
    operations = boot_jit.boot_ir.Operations(args.ir) if args.ir else None
    watch_marks, safe_end = boot_jit.profile.read_watch(watch, run)
    previous_end = -1
    for trace in args.traces:
        metadata = boot_jit.boot.load_json(trace.with_suffix(".capture.json"))
        if operations is not None:
            item = boot_jit.analyze(args.trace_processor, trace, record, watch, operations=operations)
        else:
            bracket = boot_jit.profile.capture_bracket(metadata, record, trace.stat().st_size)
            raw = boot_jit.profile.query(args.trace_processor, trace, record["pid"])
            quality = boot_jit.profile.evaluate(raw, run, watch_marks, safe_end, capture=bracket)
            if (quality["issues"] or quality["quality"] not in ("profile_and_scheduler", "scheduler_only")
                    or not quality["main_owner_observed"] or metadata.get("sched") is not True):
                raise ValueError("Incomplete or unverified scheduler window")
            bounds = quality["boottime_window"]
            item = {"age_s": bounds["process_age_s"], "phase": bounds["phase"]}
        if item["age_s"][0] <= previous_end:
            raise ValueError("Supply disjoint traces in chronological order")
        previous_end = item["age_s"][1]
        stage = classify(item, start_age)
        if stage is None and getattr(args, "include_pre_vfs4", False) and item["phase"] == "pre_vfs4":
            stage = "pre_vfs4"
        if censored and run.process_created.earliest_ns + round(item["age_s"][1]*boot_jit.profile.S) > safe_end:
            stage = None
        if cutoff is not None and round(item["age_s"][1]*boot_jit.profile.S) > cutoff:
            stage = None
        if stage == "world_loading" and start is None:
            stage = "post_vfs4_censored"
        yield trace, stage, item["age_s"], metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_window_args(parser)
    args = parser.parse_args()
    try:
        record = boot_jit.boot.load_json(args.boot)
        watch = args.watch.read_text(encoding="ascii")
        windows, excluded = [], []
        for trace, stage, _, metadata in verified_windows(args, record, watch):
            if stage is None:
                excluded.append(trace.name)
                continue
            rows = query(args.trace_processor, trace, record["pid"], role_query(trace, metadata))
            windows.append((stage, trace.name, rows))
        report = summarize(windows)
        print(json.dumps({"stages": report, "excluded": excluded}, indent=2))
        if args.right_censored:
            return 0 if any(stage["windows"] for stage in report.values()) else 1
        return 0 if all(stage["windows"] for stage in report.values()) else 1
    except (ValueError, OSError, KeyError, subprocess.SubprocessError):
        parser.error("Could not verify a saved window or query its scheduler data")


if __name__ == "__main__":
    raise SystemExit(main())
