-- Replace TIDHERE with the independently verified Android process leader.
-- Requires record_boot_profile.py --sched --memory. A missing pair is
-- inconclusive. Check parser errors, trace bounds and loss before use.
WITH target AS (
    SELECT t.utid FROM thread t LEFT JOIN process p USING(upid)
    WHERE t.tid=TIDHERE AND (p.pid IS NULL OR p.pid=TIDHERE)
), events AS (
    SELECT ts,utid,name,lead(ts) OVER w AS stop,lead(name) OVER w AS next_name
    FROM ftrace_event
    WHERE name IN ('mm_vmscan_direct_reclaim_begin','mm_vmscan_direct_reclaim_end')
    WINDOW w AS (PARTITION BY utid ORDER BY ts,id)
), pairs AS (
    SELECT * FROM events WHERE name='mm_vmscan_direct_reclaim_begin'
      AND next_name='mm_vmscan_direct_reclaim_end' AND stop>ts
), m AS (
    SELECT * FROM pairs JOIN target USING(utid)
), spans AS (
    SELECT state,min(s.ts+s.dur,m.stop)-max(s.ts,m.ts) AS ns
    FROM m JOIN thread_state s USING(utid)
    WHERE s.dur>0 AND s.ts<m.stop AND s.ts+s.dur>m.ts
)
SELECT (SELECT count(*) FROM target) AS matches,
       (SELECT count(*) FROM pairs) AS all_pairs,
       (SELECT count(*) FROM events JOIN target USING(utid))-2*(SELECT count(*) FROM m) AS bad_ends,
       (SELECT count(*) FROM m) AS main_pairs,
       (SELECT sum(stop-ts) FROM m) AS elapsed_ns,sum(ns) AS covered_ns,
       sum(ns*(state='Running')) AS cpu_ns,
       sum(ns*(state IN ('R','R+'))) AS runnable_ns
FROM spans;
