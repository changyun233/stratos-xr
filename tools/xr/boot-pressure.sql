-- Perfetto v59.1. Substitute the verified Android game PID for __PID__.
-- PSI describes the system. Closed reclaim slices measure elapsed time
-- in reclaim and may overlap across game threads or with PSI.
WITH pressure AS (
  SELECT t.name, (max(c.value)-min(c.value))/1e6 AS stall_ms,
         (max(c.ts)-min(c.ts))/1e6 AS coverage_ms
  FROM counter_track t JOIN counter c ON c.track_id=t.id
  WHERE t.name IN ('psi.mem.full','psi.mem.some','psi.io.full','psi.cpu.some')
  GROUP BY t.id,t.name HAVING count(*)>1 AND min(c.ts)<max(c.ts)
), reclaim AS (
  SELECT t.tid, s.dur/1e6 AS elapsed_ms
  FROM slice s JOIN thread_track tt ON tt.id=s.track_id
  JOIN thread t USING(utid) JOIN process p USING(upid)
  WHERE s.name='mm_vmscan_direct_reclaim' AND s.dur>0 AND p.pid=__PID__
)
SELECT name,round(stall_ms,2) AS ms,round(coverage_ms,2) AS coverage_ms FROM pressure
UNION ALL SELECT 'game_reclaim_sum',round(sum(elapsed_ms),2),NULL FROM reclaim
UNION ALL SELECT 'main_reclaim_sum',round(sum(elapsed_ms),2),NULL FROM reclaim WHERE tid=__PID__;
