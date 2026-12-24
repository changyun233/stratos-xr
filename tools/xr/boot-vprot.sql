-- Bionic ARM64 ntdll.so SHA-256 363d49bc29490391274b055145efb94522ca8d65968f7741d954d4d002b9eee2 ONLY.
-- Verify separately before substituting Android game PID for __PID__.
-- Offsets inferred from Wine source, branches and mprotect imports in this
-- stripped ELF. Report both the leaf range and the more selective caller.
WITH events AS (
  SELECT perf_session_id, min(name) AS event
  FROM perf_counter_track WHERE is_timebase=1
  GROUP BY perf_session_id HAVING count(DISTINCT name)=1
)
SELECT event, count(*) AS samples,
       count(*) FILTER (WHERE m.name GLOB '*/ntdll.so'
                        AND f.rel_pc BETWEEN 0x83640 AND 0x83b78) AS protection_range,
       count(*) FILTER (WHERE m.name GLOB '*/ntdll.so'
                        AND f.rel_pc BETWEEN 0x83640 AND 0x83b78
                        AND caller.mapping=f.mapping AND caller.rel_pc=0x8aa94) AS via_page_update
FROM perf_sample s JOIN events USING(perf_session_id)
JOIN thread t USING(utid) JOIN process p USING(upid)
LEFT JOIN stack_profile_callsite c ON c.id=s.callsite_id
LEFT JOIN stack_profile_frame f ON f.id=c.frame_id
LEFT JOIN stack_profile_mapping m ON m.id=f.mapping
LEFT JOIN stack_profile_callsite parent ON parent.id=c.parent_id
LEFT JOIN stack_profile_frame caller ON caller.id=parent.frame_id
WHERE t.tid=__PID__ AND p.pid=__PID__
GROUP BY event;
