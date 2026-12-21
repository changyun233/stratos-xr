-- Offline, using sched_switch only. These traces lack reliable process metadata.
-- Match system-wide thread labels, with the busiest WinMain as the main thread.
-- Exclude open intervals. A decoder overlapping a runnable main thread need not
-- be the reason the main thread was waiting.
CREATE OR REPLACE PERFETTO TABLE decoder_cpu AS
SELECT s.ts, s.dur, s.cpu, s.utid, t.name
FROM sched s JOIN thread t USING (utid)
WHERE s.dur > 0;

CREATE OR REPLACE PERFETTO TABLE decoder_main AS
SELECT ts, dur, state
FROM thread_state
WHERE dur > 0 AND utid = (
    SELECT utid FROM decoder_cpu WHERE name GLOB 'ACE: WinMain*'
    GROUP BY utid ORDER BY sum(dur) DESC, utid LIMIT 1
);

-- Sweep event boundaries once. Merge simultaneous switches before computing
-- running thread counts so migration causes no double-counted wall time.
CREATE OR REPLACE PERFETTO TABLE decoder_spans AS
WITH boundaries AS (
    SELECT ts, 1 AS active, 0 AS runnable FROM decoder_cpu WHERE name GLOB 'av:h264:*'
    UNION ALL
    SELECT ts + dur, -1, 0 FROM decoder_cpu WHERE name GLOB 'av:h264:*'
    UNION ALL
    SELECT ts, 0, 1 FROM decoder_main WHERE state IN ('R', 'R+')
    UNION ALL
    SELECT ts + dur, 0, -1 FROM decoder_main WHERE state IN ('R', 'R+')
    UNION ALL
    SELECT min(ts), 0, 0 FROM decoder_cpu
    UNION ALL
    SELECT max(ts + dur), 0, 0 FROM decoder_cpu
)
SELECT ts, lead(ts) OVER (ORDER BY ts) - ts AS dur,
       sum(sum(active)) OVER (ORDER BY ts) AS decoders,
       sum(sum(runnable)) OVER (ORDER BY ts) AS waiting
FROM boundaries WHERE ts IS NOT NULL GROUP BY ts;

SELECT round((max(ts + dur) - min(ts)) / 1e6, 1) AS sched_ms,
       count(DISTINCT CASE WHEN name GLOB 'av:h264:*' THEN utid END) AS decoder_threads,
       round(sum(CASE WHEN name GLOB 'av:h264:*' THEN dur ELSE 0 END) / 1e6, 1) AS decoder_cpu_ms,
       round(sum(CASE WHEN lower(name) GLOB '*steam*' THEN dur ELSE 0 END) / 1e6, 1) AS steam_label_cpu_ms,
       round(sum(CASE WHEN name = 'kswapd0' THEN dur ELSE 0 END) / 1e6, 1) AS reclaim_cpu_ms,
       (SELECT round(sum(dur) / 1e6, 1) FROM decoder_main WHERE state = 'Running') AS main_run_ms,
       (SELECT round(sum(dur) / 1e6, 1) FROM decoder_main WHERE state IN ('R', 'R+')) AS main_runnable_ms,
       (SELECT round(sum(CASE WHEN decoders > 0 THEN dur ELSE 0 END) / 1e6, 1)
        FROM decoder_spans WHERE waiting = 1) AS overlap_ms
FROM decoder_cpu;

SELECT decoders AS concurrent_decoder_threads, round(sum(dur) / 1e6, 1) AS wall_ms,
       round(sum(dur * waiting) / 1e6, 1) AS main_runnable_ms
FROM decoder_spans WHERE dur > 0 GROUP BY decoders ORDER BY decoders;
