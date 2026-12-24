-- Perfetto v59.1, PICO B3110. Use Android game PID for __PID__.
-- Count closed running slices only. CPU time is summed across each role.
WITH runs AS (
  SELECT s.cpu, s.dur, t.utid,
         CASE WHEN t.tid=p.pid THEN 'main'
              WHEN t.name GLOB 'ACE: Render*' THEN 'render'
              WHEN t.name GLOB 'ACE: WorkerThr*' THEN 'worker'
              WHEN t.name GLOB 'ACE: LongWorke*' THEN 'long_worker'
              ELSE 'other' END AS role
  FROM sched s JOIN thread t USING(utid) JOIN process p USING(upid)
  WHERE p.pid=__PID__ AND s.dur>0
)
SELECT role, count(DISTINCT utid) AS threads, min(cpu) AS min_core, max(cpu) AS max_core,
       round(sum(dur)/1e6,2) AS cpu_ms,
       round(sum(iif(cpu IN (6,7),dur,0))/1e6,2) AS prime_ms,
       sum(iif(cpu IN (6,7),1,0)) AS prime_slices
FROM runs GROUP BY role ORDER BY cpu_ms DESC;
