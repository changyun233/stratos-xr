-- Evaluate each clock separately. A ring buffer may have evicted early sched packets.
SELECT name, count(*) AS samples, round((max(ts)-min(ts))/1e9,3) AS span_s,
       min(value) AS low, max(value) AS high, max(value)-min(value) AS range
FROM counter AS c JOIN counter_track AS t ON t.id = c.track_id
WHERE name IN ('MemAvailable', 'MemFree', 'SwapFree', 'pswpin', 'pswpout', 'pgmajfault')
GROUP BY name;

SELECT round((max(ts+dur)-min(ts))/1e9,3) AS span_s,
       round(sum(CASE WHEN t.name='kswapd0' THEN s.dur ELSE 0 END)/1e9,3) AS reclaim_s
FROM sched AS s JOIN thread AS t USING(utid) WHERE s.dur>0;

SELECT t.tid,t.name,round(sum(s.dur)/1e6,1) AS cpu_ms
FROM sched AS s JOIN thread AS t USING(utid)
WHERE s.dur>0 AND (t.name GLOB 'ACE: WinMain*' OR t.name GLOB 'ACE: Render*'
    OR t.name IN ('kswapd0','zram_comp','UI Thread'))
GROUP BY t.tid ORDER BY cpu_ms DESC LIMIT 12;

-- Device-local Winlator UID for these traces only. Do not sum across GPUs.
WITH e AS (
    SELECT extract_arg(arg_set_id,'gpu_id') AS gpu, extract_arg(arg_set_id,'uid') AS uid,
           extract_arg(arg_set_id,'total_active_duration_ns') AS d,
           extract_arg(arg_set_id,'start_time_ns') AS a, extract_arg(arg_set_id,'end_time_ns') AS b
    FROM ftrace_event WHERE name='gpu_work_period'
)
SELECT gpu, count(*) AS periods, round(sum(d)/1e9,3) AS active_s,
       round((max(b)-min(a))/1e9,3) AS window_s
FROM e WHERE uid=10179 GROUP BY gpu;

SELECT name,value FROM stats WHERE value>0 AND severity <> 'info' LIMIT 15;

-- Which CPUs did the title actually use in the retained scheduler window?
SELECT t.name, t.tid, s.cpu, round(sum(s.dur)/1e6,1) AS run_ms
FROM sched s JOIN thread t USING(utid)
WHERE (t.name GLOB 'ACE: Render*' OR t.name GLOB 'ACE: WinMain*') AND dur>0
GROUP BY t.tid,s.cpu HAVING run_ms>40 ORDER BY run_ms DESC LIMIT 12;

SELECT t.tid,t.name,s.state,round(sum(s.dur)/1e6,1) AS ms
FROM thread_state s JOIN thread t USING(utid)
WHERE (t.name GLOB 'ACE: Render*' OR t.name GLOB 'ACE: WinMain*') AND dur>0
GROUP BY t.tid,s.state HAVING ms>10 ORDER BY ms DESC LIMIT 14;

-- A sleeping thread's waker is recorded on the next runnable interval.
-- Only charge that worker's overlap with this particular render sleep.
WITH states AS (
    SELECT t.name, t.tid, s.ts, s.state, s.dur,
           lead(s.waker_utid) OVER (PARTITION BY s.utid ORDER BY s.ts) AS waker
    FROM thread_state AS s JOIN thread AS t USING(utid)
    WHERE t.name GLOB 'ACE: Render*' OR t.name GLOB 'ACE: WinMain*'
), waits AS (
    SELECT a.tid, a.name, a.ts, a.dur, w.name AS waker_name,
           sum(min(s.ts+s.dur,a.ts+a.dur)-max(s.ts,a.ts)) AS cpu_ns
    FROM states AS a JOIN thread AS w ON a.waker=w.utid
    JOIN sched AS s ON s.utid=a.waker AND s.dur>0 AND s.ts<a.ts+a.dur AND s.ts+s.dur>a.ts
    WHERE w.tid<>0 AND a.state='S' AND a.dur>100000000
    GROUP BY a.tid,a.ts
)
SELECT tid,name,waker_name,count(*) AS n,
       round(avg(dur)/1e6,1) AS mean_sleep_ms,
       round(avg(cpu_ns)/1e6,1) AS mean_waker_cpu_ms,
       round(100.0*sum(cpu_ns)/sum(dur),1) AS overlap_pct
FROM waits GROUP BY tid,waker_name ORDER BY n DESC LIMIT 12;
