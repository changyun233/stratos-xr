-- Perfetto v59.1. Replace __PID__ with the Android game PID.
-- The waker belongs to the runnable interval AFTER interruptible sleep.
-- These are associations, not measurements of work performed by the waker.
WITH states AS (
  SELECT s.ts, s.dur, s.state,
         lead(s.ts) OVER seq AS next_ts,
         lead(s.state) OVER seq AS next_state,
         lead(s.waker_utid) OVER seq AS waker
  FROM thread_state s JOIN thread t USING(utid)
  WHERE t.tid=__PID__
  WINDOW seq AS (PARTITION BY s.utid ORDER BY s.ts,s.id)
)
SELECT CASE WHEN w.name GLOB 'ACE: Render*' THEN 'render'
            WHEN w.name GLOB 'ACE: WorkerThr*' THEN 'worker'
            WHEN w.name GLOB 'ACE: LongWorke*' THEN 'long_worker'
            WHEN w.name GLOB 'ACE: InputPlat*' THEN 'input'
            WHEN w.name='wineserver' THEN 'wineserver'
            WHEN w.utid IS NULL THEN 'unknown'
            ELSE 'other' END AS role,
       count(*) AS sleeps, round(sum(s.dur)/1e6,1) AS sleep_ms
FROM states s LEFT JOIN thread w
  ON w.utid=s.waker AND s.next_ts=s.ts+s.dur AND s.next_state='R'
WHERE s.state='S' AND s.dur>0 GROUP BY role ORDER BY sleep_ms DESC;
