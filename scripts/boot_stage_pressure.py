#!/usr/bin/env python3
"""Audit sibling CPU occupancy and memory pressure in saved Direct windows."""

import argparse
import json
import math
from pathlib import Path
import subprocess

if __package__:
    from .boot_stage_wakers import add_window_args, boot_jit, query, verified_windows
    from . import boot_stages, window_pressure
else:
    from boot_stage_wakers import add_window_args, boot_jit, query, verified_windows
    import boot_stages
    import window_pressure


CORE_STATES_SQL = """
WITH RECURSIVE target AS (
  SELECT t.utid FROM thread t JOIN process p USING(upid) WHERE t.tid=__PID__ AND p.pid=__PID__
), sequence AS (
  SELECT s.id,s.ts,s.dur,s.state,lag(s.state) OVER seq AS previous_state,
         lag(s.ts) OVER seq AS previous_ts,lag(s.dur) OVER seq AS previous_dur,
         lag(s.ucpu) OVER seq AS previous_core
  FROM thread_state s JOIN target t USING(utid)
  WINDOW seq AS (ORDER BY s.ts,s.id)
), ready AS MATERIALIZED (
  SELECT m.id,m.ts,m.ts+m.dur AS end_ns,m.previous_core,u.cpu,u.machine_id,
         (SELECT count(*) FROM sched s JOIN target USING(utid)
          WHERE s.ts=m.previous_ts AND s.dur=m.previous_dur AND s.ucpu=m.previous_core)=1 AS verified
  FROM sequence m LEFT JOIN cpu u ON u.id=m.previous_core
  WHERE m.dur>0 AND m.state IN ('R','R+') AND m.previous_state='Running'
    AND m.previous_ts+m.previous_dur=m.ts
), tile_size AS (SELECT 50000000 AS ns),
wait_tiles(id,tile,last_tile) AS (
  SELECT id,ts/ns,(end_ns-1)/ns FROM ready,tile_size WHERE verified
  UNION ALL SELECT id,tile+1,last_tile FROM wait_tiles WHERE tile<last_tile
), cpu_tiles(ts,end_ns,cpu,ucpu,machine_id,utid,tile,last_tile) AS MATERIALIZED (
  SELECT s.ts,s.ts+s.dur,u.cpu,s.ucpu,u.machine_id,s.utid,s.ts/ns,(s.ts+s.dur-1)/ns
  FROM sched s JOIN cpu u ON u.id=s.ucpu CROSS JOIN tile_size
  WHERE s.dur>0 AND u.cpu BETWEEN 0 AND 7
  UNION ALL
  SELECT ts,end_ns,cpu,ucpu,machine_id,utid,tile+1,last_tile FROM cpu_tiles WHERE tile<last_tile
), overlap AS MATERIALIZED (
  SELECT w.id,c.cpu,max(r.ts,c.ts,c.tile*ns) AS begin_ns,
         min(r.end_ns,c.end_ns,(c.tile+1)*ns) AS end_ns,
         CASE WHEN t.tid=0 THEN 'idle' WHEN t.utid IS NOT NULL THEN 'busy' ELSE 'unknown' END AS status
  FROM wait_tiles w JOIN ready r USING(id)
  JOIN cpu_tiles c ON c.tile=w.tile AND c.machine_id IS r.machine_id
    AND c.ucpu!=r.previous_core AND c.ts<r.end_ns AND c.end_ns>r.ts
  LEFT JOIN thread t USING(utid) CROSS JOIN tile_size
), edges AS (
  SELECT id,ts FROM ready UNION SELECT id,end_ns FROM ready
  UNION SELECT id,begin_ns FROM overlap UNION SELECT id,end_ns FROM overlap
), pieces AS (
  SELECT id,ts,lead(ts) OVER (PARTITION BY id ORDER BY ts) AS end_ns FROM edges
), core_states AS (
  SELECT p.id,p.ts,p.end_ns,o.cpu,
         CASE WHEN count(o.status)=1 THEN min(o.status) ELSE 'unknown' END AS status
  FROM pieces p LEFT JOIN overlap o ON o.id=p.id AND o.begin_ns<=p.ts AND o.end_ns>=p.end_ns
  WHERE p.end_ns>p.ts GROUP BY p.id,p.ts,p.end_ns,o.cpu
)
"""

SIBLING_SQL = CORE_STATES_SQL + """
, state_counts AS (
  SELECT id,ts,end_ns,
         coalesce(sum(cpu<=5 AND status='idle'),0) AS idle_6,
         coalesce(sum(cpu<=5 AND status='busy'),0) AS busy_6,
         coalesce(sum(cpu>=6 AND status='idle'),0) AS idle_prime,
         coalesce(sum(cpu>=6 AND status='busy'),0) AS busy_prime,
         sum(status='idle') AS idle_8,sum(status='busy') AS busy_8
  FROM core_states GROUP BY id,ts,end_ns
), candidates AS (
  SELECT '0-5' AS cores, CASE WHEN r.verified AND r.cpu BETWEEN 0 AND 5 THEN idle_6 ELSE 0 END AS idle,
         CASE WHEN r.verified AND r.cpu BETWEEN 0 AND 5 THEN busy_6 ELSE 0 END AS busy,
         5 AS expected, c.end_ns-c.ts AS dur
  FROM state_counts c JOIN ready r USING(id)
  UNION ALL
  SELECT '0-7',CASE WHEN r.verified AND r.cpu BETWEEN 0 AND 7 THEN idle_8 ELSE 0 END,
         CASE WHEN r.verified AND r.cpu BETWEEN 0 AND 7 THEN busy_8 ELSE 0 END,
         7,c.end_ns-c.ts FROM state_counts c JOIN ready r USING(id)
  UNION ALL
  SELECT '6-7',CASE WHEN r.verified AND r.cpu BETWEEN 6 AND 7 THEN idle_prime ELSE 0 END,
         CASE WHEN r.verified AND r.cpu BETWEEN 6 AND 7 THEN busy_prime ELSE 0 END,
         1,c.end_ns-c.ts FROM state_counts c JOIN ready r USING(id)
)
SELECT cores, sum(dur) AS eligible_ns,
       sum(CASE WHEN idle>0 THEN dur ELSE 0 END) AS any_other_idle_ns,
       sum(CASE WHEN busy=expected THEN dur ELSE 0 END) AS all_other_busy_ns,
       sum(CASE WHEN idle=0 AND busy!=expected THEN dur ELSE 0 END) AS unknown_ns
FROM candidates GROUP BY cores
"""

IDLE_FREQUENCY_SQL = CORE_STATES_SQL + """
, points AS (
  SELECT t.cpu,t.machine_id,c.ts,CASE WHEN min(c.value)=max(c.value) THEN min(c.value) END AS khz
  FROM cpu_counter_track t JOIN counter c ON c.track_id=t.id
  WHERE t.name='cpufreq' AND t.cpu IN (6,7)
  GROUP BY t.cpu,t.machine_id,c.ts
), frequencies AS (
  SELECT cpu,machine_id,ts,khz,lead(ts) OVER (PARTITION BY cpu,machine_id ORDER BY ts) AS end_ns
  FROM points
), idle AS (
  SELECT s.cpu,r.machine_id,s.ts,s.end_ns FROM core_states s JOIN ready r USING(id)
  WHERE s.cpu IN (6,7) AND s.status='idle'
), overlaps AS (
  SELECT i.cpu,f.khz,min(i.end_ns,f.end_ns)-max(i.ts,f.ts) AS dur
  FROM idle i JOIN frequencies f
    ON f.cpu=i.cpu AND f.machine_id IS i.machine_id AND f.ts<i.end_ns AND f.end_ns>i.ts
  WHERE f.khz>0 AND f.end_ns<=f.ts+2000000000
)
SELECT cpu,khz,sum(dur) AS ns FROM overlaps GROUP BY cpu,khz
UNION ALL
SELECT cpu,NULL,sum(end_ns-ts) FROM idle GROUP BY cpu
"""

READY_ORIGIN_SQL = CORE_STATES_SQL + """
SELECT CASE WHEN verified THEN cpu END AS cpu,sum(end_ns-ts) AS ready_ns
FROM ready GROUP BY 1
"""

RUNNING_FREQUENCY_SQL = """
WITH running AS (
  SELECT u.cpu,u.machine_id,s.ts,s.ts+s.dur AS end_ns
  FROM sched s JOIN cpu u ON u.id=s.ucpu JOIN thread t USING(utid) JOIN process p USING(upid)
  WHERE s.dur>0 AND t.tid=__PID__ AND p.pid=__PID__
), points AS (
  SELECT t.cpu,t.machine_id,c.ts,CASE WHEN min(c.value)=max(c.value) THEN min(c.value) END AS khz
  FROM cpu_counter_track t JOIN counter c ON c.track_id=t.id WHERE t.name='cpufreq'
  GROUP BY t.cpu,t.machine_id,c.ts
), frequencies AS (
  SELECT cpu,machine_id,ts,khz,lead(ts) OVER (PARTITION BY cpu,machine_id ORDER BY ts) AS end_ns
  FROM points
), covered AS (
  SELECT r.cpu,min(r.end_ns,f.end_ns)-max(r.ts,f.ts) AS dur,f.khz
  FROM running r JOIN frequencies f ON f.cpu=r.cpu AND f.machine_id IS r.machine_id
    AND f.ts<r.end_ns AND f.end_ns>r.ts
  WHERE f.khz>0 AND f.end_ns<=f.ts+2000000000
), observed AS (
  SELECT cpu,sum(dur) AS covered_ns,round(sum(dur*khz)/sum(dur)) AS weighted_khz
  FROM covered GROUP BY cpu
)
SELECT r.cpu,sum(r.end_ns-r.ts) AS running_ns,o.covered_ns,o.weighted_khz
FROM running r LEFT JOIN observed o USING(cpu) GROUP BY r.cpu
"""

MEMORY_SQL = """
WITH points AS (
  SELECT t.name,c.track_id,c.ts,c.value,
         lag(c.value) OVER (PARTITION BY c.track_id ORDER BY c.ts,c.id) AS previous,
         lag(c.ts) OVER (PARTITION BY c.track_id ORDER BY c.ts,c.id) AS previous_ts
  FROM counter_track t JOIN counter c ON c.track_id=t.id
  WHERE t.name IN ('psi.mem.some','psi.mem.full','pgfault','pgmajfault','pswpin','pswpout')
), counters AS (
  SELECT name, (max(value)-min(value)) AS amount, max(ts)-min(ts) AS coverage_ns
  FROM points GROUP BY name
  HAVING count(DISTINCT track_id)=1 AND count(*)>1 AND min(value)>=0 AND
         sum(CASE WHEN value<previous OR ts=previous_ts THEN 1 ELSE 0 END)=0
), game AS (
  SELECT t.utid,t.tid FROM thread t JOIN process p USING(upid) WHERE p.pid=__PID__
), reclaim AS (
  SELECT 'game_reclaim' AS name,s.ts,s.ts+s.dur AS finish FROM slice s
  JOIN thread_track tt ON tt.id=s.track_id JOIN game g USING(utid)
  WHERE s.name='mm_vmscan_direct_reclaim' AND s.dur>0
  UNION ALL
  SELECT 'main_reclaim',s.ts,s.ts+s.dur FROM slice s
  JOIN thread_track tt ON tt.id=s.track_id JOIN game g USING(utid)
  WHERE s.name='mm_vmscan_direct_reclaim' AND s.dur>0 AND g.tid=__PID__
), prior AS (
  SELECT *,max(finish) OVER (PARTITION BY name ORDER BY ts,finish
      ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS previous_end FROM reclaim
)
SELECT name,amount,coverage_ns,NULL AS episodes FROM counters
UNION ALL
SELECT name,sum(max(0,finish-max(ts,coalesce(previous_end,ts)))),NULL,count(*) FROM prior GROUP BY name
"""

MAIN_STATE_SQL = """
SELECT CASE WHEN s.state='Running' THEN 'running'
            WHEN s.state IN ('R','R+') THEN 'ready' ELSE 'other' END AS state,
       sum(s.dur) AS ns
FROM thread_state s JOIN thread t USING(utid) JOIN process p USING(upid)
WHERE s.dur>0 AND t.tid=__PID__ AND p.pid=__PID__
GROUP BY 1
"""

POOL_LEAVES_SQL = """
WITH cycles AS (
  SELECT DISTINCT perf_session_id FROM perf_counter_track WHERE is_timebase=1 AND name='cpu-cycles'
), frames AS (
  SELECT CASE
           WHEN lower(m.name) GLOB '*winegstreamer*' OR lower(m.name) GLOB '*libgst*' THEN 'media_leaf'
           WHEN lower(f.name) GLOB '*memcpy*' OR lower(f.name) GLOB '*memmove*' THEN 'copy_leaf'
           WHEN lower(f.name) GLOB '*memset*' THEN 'set_leaf'
           WHEN m.name IS NULL OR m.name='' THEN 'unresolved_leaf'
           ELSE 'other_named_leaf'
         END AS kind
  FROM perf_sample s JOIN cycles USING(perf_session_id)
  JOIN thread t USING(utid) JOIN process p USING(upid)
  LEFT JOIN stack_profile_callsite c ON c.id=s.callsite_id
  LEFT JOIN stack_profile_frame f ON f.id=c.frame_id
  LEFT JOIN stack_profile_mapping m ON m.id=f.mapping
  WHERE p.pid=__PID__ AND t.name='wine_threadpool'
)
SELECT kind,count(*) AS n FROM frames GROUP BY kind
"""

POOL_RUNTIME_SQL = """
WITH own AS (
  SELECT t.name,max(0,min(s.ts+s.dur,b.end_ts)-max(s.ts,b.start_ts)) AS ns
  FROM sched s JOIN thread t USING(utid) JOIN process p USING(upid)
  CROSS JOIN trace_bounds b
  WHERE p.pid=__PID__ AND s.dur>0 AND s.ts<b.end_ts AND s.ts+s.dur>b.start_ts
)
SELECT count(*) AS closed_slices,
       coalesce(sum(ns),0) AS game_ns,
       coalesce(sum(CASE WHEN name='wine_threadpool' THEN ns ELSE 0 END),0) AS pool_ns,
       coalesce(sum(CASE WHEN name IS NULL OR name='' THEN ns ELSE 0 END),0) AS unnamed_ns
FROM own
"""

PHASES = {
    "create_to_vfs3": ("process_created", "vfs3_completed"),
    "vfs4": ("vfs3_completed", "vfs4_completed"),
    "vfs4_to_start": ("vfs4_completed", "start_confirmed"),
    "start_to_menu": ("start_confirmed", "menu_ready"),
}
CPU_NUMBERS = frozenset(str(cpu) for cpu in range(8))

def context(watch_rows, age):
    # Legacy age uses integer wall clock minus integer boot/start. Pad
    # mask brackets for quantization and label memory samples as nearby.
    nearby = [(int(row["age_s"]), row) for row in watch_rows
              if age[0]-12 <= int(row["age_s"]) <= age[1]+12]
    left = [index for index, (ts, _) in enumerate(nearby) if ts <= math.floor(age[0])-2]
    right = [index for index, (ts, _) in enumerate(nearby) if ts >= math.ceil(age[1])+2]
    allowed = None
    if left and right:
        bracket = nearby[left[-1]:right[0]+1]
        if (bracket and all(0 < b[0]-a[0] <= 8 for a,b in zip(bracket, bracket[1:]))
                and len({r.get("cpus") for _,r in bracket}) == 1):
            allowed = bracket[0][1].get("cpus")
    values = {}
    for name in ("avail_MiB", "game_swap_MiB"):
        values[name] = [[ts, window_pressure.value(row, name)] for ts,row in nearby
                        if age[0]-6 <= ts <= age[1]+6 and row.get(name, "-") != "-"]
    return {"watch_observed_mask": allowed if allowed in ("0-5", "0-7", "6-7") else None,
            "watch_nearby_instant_samples": values}


def read_memory(path, record):
    data = path.read_text(encoding="ascii")
    lines = data.splitlines()
    if not data.endswith("\n"):
        lines.pop()
    if not lines:
        raise ValueError("No memory observation header")
    identity = json.loads(lines[0])
    if (identity.get("version") != 1 or identity.get("clock") != boot_stages.CLOCK
            or boot_stages.identity(identity) != boot_stages.identity(record)):
        raise ValueError("Memory stream does not match game identity")
    rows = []
    previous = -1
    for line in lines[1:]:
        row = json.loads(line)
        first,last = row.get("first_ns"),row.get("last_ns")
        if (row.get("kind") not in ("sample","rollup") or type(first) is not int or type(last) is not int
                or not max(0, previous) <= first <= last):
            raise ValueError("Invalid observation bounds")
        if any(value is not None and (type(value) is not int or value < 0)
               for key,value in row.items() if key != "kind"):
            raise ValueError("Invalid memory observation")
        rows.append(row)
        previous = first
    return rows


def read_thermal(path, created):
    data = path.read_text(encoding="ascii")
    lines = data.splitlines()
    if not data.endswith("\n"):
        lines = lines[:-1]
    output = []
    end = -1
    for line in lines:
        row = json.loads(line)
        before = boot_jit.boot.read_bounds(row["before"], "thermal before")
        after = boot_jit.boot.read_bounds(row["after"], "thermal after")
        age = [before.earliest_ns-created.latest_ns, after.latest_ns-created.earliest_ns]
        status,caps = row.get("status"),row.get("cpu_cap_khz")
        if (row.get("clock") != boot_stages.CLOCK or not max(0,end+1) <= age[0] <= age[1]
                or before.latest_ns > after.earliest_ns
                or row.get("game_age_ns") != {"earliest": age[0], "latest": age[1]}
                or (status is not None and (type(status) is not int or not 0 <= status <= 6))
                or not isinstance(caps, dict) or any(key not in CPU_NUMBERS
                    or (val is not None and (type(val) is not int or val <= 0)) for key,val in caps.items())):
            raise ValueError("Thermal stream lacks the same-run clock or has malformed values")
        output.append({"age_s":[bound/1e9 for bound in age],"status":status,"cpu_cap_khz":caps})
        end = age[1]
    return output


def thermal_context(rows, age):
    # The brackets describe observations only. A sampled status is not
    # extended to neighboring seconds or used to exclude windows.
    a,b = age
    before = [r for r in rows if a-30 <= r["age_s"][0] and r["age_s"][1] <= a]
    after = [r for r in rows if b <= r["age_s"][0] and r["age_s"][1] <= b+30]
    inside = [r for r in rows if r["age_s"][1]>a and r["age_s"][0]<b]
    return {"before":before[-1] if before else None,"window_overlap":inside,"after":after[0] if after else None}


def stream_context(stream, start, end):
    inside = [row for row in stream if start <= row["first_ns"] <= row["last_ns"] <= end]
    samples = [row for row in stream if row["kind"] == "sample"]
    left = [row for row in samples if start-10**10 <= row["last_ns"] <= start]
    right = [row for row in samples if end <= row["first_ns"] <= end+10**10]
    enclosing = None
    if left and right:
        before, after = left[-1], right[0]
        fields = ("minor_faults", "major_faults", "vm_swap_kib", "swap_in_pages", "swap_out_pages",
                  "memory_psi_some_us", "memory_psi_full_us", "main_ready_ns")
        delta = {}
        for field in fields:
            old, new = before.get(field), after.get(field)
            delta[field] = (new-old if old is not None and new is not None
                            and (new >= old or field == "vm_swap_kib") else None)
        enclosing = {
            "elapsed_ns": [after["first_ns"]-before["last_ns"], after["last_ns"]-before["first_ns"]],
            "delta": delta,
        }
        enclosing["swap_uncompressed_bytes"] = swap_bytes(delta, (before, after))
    return {"inside": inside, "enclosing_sample_delta": enclosing}


def swap_bytes(delta, observations):
    page_sizes = {row.get("page_size_bytes") for row in observations}
    page_size = next(iter(page_sizes)) if len(page_sizes) == 1 else None
    if (type(page_size) is not int or not 4096 <= page_size <= 65536 or page_size & (page_size-1)):
        return None
    return {key: delta[key]*page_size if delta[key] is not None else None
            for key in ("swap_in_pages", "swap_out_pages")}


def phase_table(milestones, stream, phases=PHASES):
    report = {}
    for phase, (first,last) in phases.items():
        begin, end = milestones.get(first), milestones.get(last)
        if not begin or not end:
            report[phase] = None
            continue
        left = boot_jit.boot.Bounds(**begin["bounds"])
        right = boot_jit.boot.Bounds(**end["bounds"])
        inside = [row for row in stream if left.latest_ns <= row["first_ns"] <= row["last_ns"] <= right.earliest_ns]
        samples = [row for row in inside if row["kind"] == "sample"]
        rollups = [row for row in inside if row["kind"] == "rollup"]
        stats = {"samples": len(samples), "rollups": len(rollups),
                 "rollup_reads": [{"elapsed_upper_ns": row["last_ns"]-row["first_ns"],
                                   "pss_kib": row.get("pss_kib"), "swap_pss_kib": row.get("swap_pss_kib")}
                                  for row in rollups]}
        available = [row.get("mem_available_kib") for row in samples if row.get("mem_available_kib") is not None]
        stats["min_sampled_mem_available_kib"] = min(available) if available else None
        if len(samples) > 1:
            a,b = samples[0],samples[-1]
            ideal = [max(0,b["first_ns"]-a["last_ns"]), b["last_ns"]-a["first_ns"]]
            stats["observed_interval_ns"] = ideal
            stats["max_sample_gap_upper_ns"] = max(right["last_ns"]-left["first_ns"]
                                                  for left,right in zip(samples,samples[1:]))
            fields = ("minor_faults","major_faults","main_running_ns","main_ready_ns",
                      "vm_swap_kib","swap_in_pages","swap_out_pages","memory_psi_some_us","memory_psi_full_us")
            delta = {}
            for key in fields:
                values = [row.get(key) for row in samples]
                complete = None not in values
                monotonic = complete and all(right >= left for left,right in zip(values,values[1:]))
                delta[key] = values[-1]-values[0] if complete and (monotonic or key=="vm_swap_kib") else None
            stats["delta"] = delta
            stats["swap_uncompressed_bytes"] = swap_bytes(delta, samples)
            cpu, ready = delta["main_running_ns"], delta["main_ready_ns"]
            if cpu is not None and ready is not None and cpu+ready <= ideal[1]:
                stats["main_unaccounted_ns"] = [max(0, endpoint-cpu-ready) for endpoint in ideal]
        report[phase] = {"wall_ns": boot_jit.boot.report_duration(right.since(left)), "memory": stats}
    return report


def frequency_summary(rows):
    totals = {}
    known = {}
    for row in rows:
        cpu,ns = int(row["cpu"]), int(row["ns"])
        if row["khz"] in (None, "", "[NULL]"):
            totals[cpu] = ns
        else:
            known.setdefault(cpu, {})[int(float(row["khz"]))] = ns
    result = {}
    for cpu,total in totals.items():
        values = known.get(cpu, {})
        covered = sum(values.values())
        if covered > total:
            raise ValueError("Frequency intervals exceed CPU idle coverage")
        result[cpu] = {"idle_core_ns": total, "covered_core_ns": covered, "frequencies_khz": values}
    return result


def summarize_window(trace, age, scheduler, memory, watch_rows, capture, optional, frequency=()):
    by_cores = {}
    for row in scheduler:
        ns = {key: int(value) for key,value in row.items() if key != "cores"}
        if sum(value for key,value in ns.items() if key != "eligible_ns") != ns["eligible_ns"]:
            raise ValueError("Sibling CPU intervals do not account for post-running ready time")
        by_cores[row["cores"]] = ns
    if len({ns["eligible_ns"] for ns in by_cores.values()}) > 1:
        raise ValueError("Candidate core sets disagree on the ready time denominator")
    pressure = {}
    for row in memory:
        pressure[row["name"]] = {key: int(float(value)) for key,value in row.items()
                                 if key != "name" and value not in ("", "[NULL]")}
    for key in ("psi.mem.some","psi.mem.full","pgfault","pgmajfault","pswpin","pswpout"):
        pressure.setdefault(key,None)
    for key in ("main_reclaim","game_reclaim"):
        pressure.setdefault(key, {"amount": None, "episodes": 0} if capture.get("memory") is True else None)
    return {"trace":trace, "age_s":age, "siblings":by_cores, "pressure":pressure,
            **context(watch_rows, age), "stream_samples":optional, "idle_cpu_6_7_frequency": frequency_summary(frequency)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_window_args(parser)
    parser.add_argument("--memory-stream", type=Path, help="same-run low-frequency observations")
    parser.add_argument("--thermal-stream", type=Path, help="optional observations with verified same-run clock bounds")
    parser.add_argument("--idle-frequency", action="store_true", help="also analyze frequency coverage of idle CPU 6–7")
    parser.add_argument("--running-frequency", action="store_true", help="report target on-CPU frequency per core")
    parser.add_argument("--pool-leaves", action="store_true", help="include grouped cycle leaves for Wine's shared pool")
    parser.add_argument("--pool-runtime", action="store_true", help="include closed scheduler runtime by game and Wine pool")
    parser.add_argument("--include-pre-vfs4", action="store_true", help="include clearly pre-VFS4 scheduler windows")
    args = parser.parse_args()
    try:
        record = boot_jit.boot.load_json(args.boot)
        watch = args.watch.read_text(encoding="ascii")
        watch_rows,_ = window_pressure.table(watch, ("age_s", "avail_MiB", "game_swap_MiB"))
        stream = read_memory(args.memory_stream, record) if args.memory_stream else []
        created = boot_jit.stages.read_run(record, boot_jit.boot.PICO).process_created
        thermal = read_thermal(args.thermal_stream,created) if args.thermal_stream else []
        if args.censor_age_s is not None:
            stream = [row for row in stream if row["last_ns"] <= created.earliest_ns + args.censor_age_s]
        result = {"vfs4": [], "world_loading": [], "excluded": []}
        if args.right_censored:
            result["post_vfs4_censored"] = []
        if args.include_pre_vfs4:
            result["pre_vfs4"] = []
        for trace,stage,age,metadata in verified_windows(args, record, watch):
            if stage is None:
                result["excluded"].append(trace.name)
                continue
            start = created.latest_ns + round(age[0]*boot_jit.profile.S)
            end = created.earliest_ns + round(age[1]*boot_jit.profile.S)
            optional = stream_context(stream, start, end)
            frequency = query(args.trace_processor,trace,record["pid"],IDLE_FREQUENCY_SQL) if args.idle_frequency else ()
            entry = summarize_window(
                trace.name,age,query(args.trace_processor,trace,record["pid"],SIBLING_SQL),
                query(args.trace_processor,trace,record["pid"],MEMORY_SQL),watch_rows,metadata,optional,frequency,
            )
            entry["main_thread_state_ns"] = {
                row["state"]: int(row["ns"])
                for row in query(args.trace_processor,trace,record["pid"],MAIN_STATE_SQL)
            }
            if args.thermal_stream:
                entry["thermal_observations"] = thermal_context(thermal,age)
            if args.pool_leaves:
                entry["wine_pool_cycle_leaves"] = {
                    row["kind"]: int(row["n"])
                    for row in query(args.trace_processor,trace,record["pid"],POOL_LEAVES_SQL)
                }
            if args.pool_runtime:
                (runtime,) = query(args.trace_processor,trace,record["pid"],POOL_RUNTIME_SQL)
                entry["game_scheduler_runtime_ns"] = {key: int(value) for key,value in runtime.items()}
            if args.running_frequency:
                entry["main_running_frequency"] = [
                    {key: None if value in ("", "[NULL]") else int(float(value)) for key,value in row.items()}
                    for row in query(args.trace_processor,trace,record["pid"],RUNNING_FREQUENCY_SQL)
                ]
                entry["ready_origin_cpu"] = [
                    {key: None if value in ("", "[NULL]") else int(value) for key,value in row.items()}
                    for row in query(args.trace_processor,trace,record["pid"],READY_ORIGIN_SQL)
                ]
            result[stage].append(entry)
        marks = boot_jit.boot.load_json(args.marks) if args.marks else None
        milestones = boot_stages.analyze(record, watch=watch, marks=marks)["milestones"]
        result["phase_table"] = phase_table(milestones, stream)
        if args.thermal_stream:
            result["thermal_observations"] = thermal
        result["right_censored"] = args.right_censored
        if args.right_censored and args.censor_age_s is not None:
            cutoff = created.earliest_ns + args.censor_age_s
            observed = milestones | {"cutoff": {"bounds": {"earliest_ns": cutoff, "latest_ns": cutoff}}}
            result["censor_age_s"] = args.censor_age_s / boot_jit.profile.S
            result["observed_post_vfs4_prefix"] = phase_table(
                observed,stream,{"post_vfs4_to_cutoff": ("vfs4_completed", "cutoff")},
            )["post_vfs4_to_cutoff"]
        print(json.dumps(result, indent=2))
        if args.right_censored:
            return 0 if any(result[key] for key in ("vfs4", "world_loading", "post_vfs4_censored")) else 1
        return 0 if result["vfs4"] and result["world_loading"] else 1
    except (ValueError, OSError, KeyError, subprocess.SubprocessError):
        parser.error("Could not verify a window, the memory stream, or the local Perfetto query")


if __name__ == "__main__":
    raise SystemExit(main())
