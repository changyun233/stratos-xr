-- The successor state owns the original sched_waking attribution.
WITH selected AS (
    SELECT t.utid, t.tid, t.name, p.pid
    FROM thread t LEFT JOIN process p USING (upid)
    WHERE t.tid IN (__TIDS__) OR (__WAKE_THREADS__)
), states AS (
    SELECT s.utid, s.ts, s.dur, s.state,
           lead(s.ts) OVER by_thread AS next_ts,
           lead(s.state) OVER by_thread AS next_state,
           lead(s.waker_utid) OVER by_thread AS next_waker
    FROM thread_state s JOIN selected USING (utid)
    WINDOW by_thread AS (PARTITION BY s.utid ORDER BY s.ts, s.id)
)
SELECT t.utid, t.tid, t.name, t.pid, s.ts, s.dur, s.state,
       w.tid AS waker_tid, w.name AS waker_name
FROM states s JOIN selected t USING (utid)
LEFT JOIN thread w ON w.utid = s.next_waker
  AND s.next_state IN ('R', 'R+') AND s.ts + s.dur = s.next_ts
WHERE s.dur > 0
ORDER BY t.utid, s.ts;
