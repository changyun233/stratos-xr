-- Android game PID for __PID__. These are size matches, NOT ownership.
-- FEX 2610 uses 16..128 MiB allocations with the final 4 KiB protected.
-- Keep events separate. Include unmapped samples in the denominator.
WITH events AS (
  SELECT perf_session_id, min(name) AS event
  FROM perf_counter_track WHERE is_timebase=1
  GROUP BY perf_session_id HAVING count(DISTINCT name)=1
), leaves AS (
  SELECT event,
    CASE WHEN t.tid=p.pid THEN 'main'
         WHEN t.name GLOB 'ACE: WorkerThr*' THEN 'worker'
         WHEN t.name GLOB 'ACE: LongWorke*' THEN 'long_worker'
         WHEN t.name GLOB 'ACE: Render*' THEN 'render'
         ELSE 'other' END AS role,
    CASE WHEN m.end>m.start AND f.rel_pc>=0 THEN
      CASE WHEN m.name='' AND m.end-m.start+4096 IN (16777216,33554432,67108864,134217728)
           THEN 'size_match' WHEN m.name='' THEN 'other_anonymous' ELSE 'named' END
      ELSE 'missing' END AS category
  FROM perf_sample s JOIN events USING(perf_session_id)
  JOIN thread t USING(utid) JOIN process p USING(upid)
  LEFT JOIN stack_profile_callsite c ON c.id=s.callsite_id
  LEFT JOIN stack_profile_frame f ON f.id=c.frame_id
  LEFT JOIN stack_profile_mapping m ON m.id=f.mapping
  WHERE p.pid=__PID__
)
SELECT event, role, count(*) AS samples,
       sum(category='size_match') AS size_match,
       sum(category='other_anonymous') AS other_anonymous,
       sum(category='named') AS named, sum(category='missing') AS missing
FROM leaves GROUP BY event,role ORDER BY event,role;
