-- Perfetto v59.1. Replace __PID__ with the Android game PID.
-- Sum closed intervals per role. Parallel threads overlap in wall time.
WITH states AS (
  SELECT t.utid, s.state, s.dur,
    CASE WHEN t.tid=p.pid THEN 'main'
         WHEN t.name GLOB 'ACE: Render*' THEN 'render'
         WHEN t.name GLOB 'ACE: WorkerThr*' THEN 'worker'
         WHEN t.name GLOB 'ACE: LongWorke*' THEN 'long_worker'
         WHEN t.name GLOB 'ACE: METhread*' THEN 'media'
         WHEN t.name GLOB 'wine_threadpoo*' THEN 'wine_pool'
         WHEN t.name GLOB 'vkd3d_queue*' THEN 'vkd3d_queue'
         ELSE 'other' END AS role
  FROM thread_state s JOIN thread t USING(utid) JOIN process p USING(upid)
  WHERE p.pid=__PID__ AND s.dur>0
)
SELECT role, count(DISTINCT utid) AS threads,
       round(sum(iif(state='Running',dur,0))/1e6,1) AS cpu_ms,
       round(sum(iif(state IN ('R','R+'),dur,0))/1e6,1) AS runnable_ms,
       round(sum(iif(state='D',dur,0))/1e6,1) AS uninterruptible_ms
FROM states GROUP BY role ORDER BY cpu_ms DESC;
