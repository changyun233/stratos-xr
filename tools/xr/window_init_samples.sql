-- Substitute TIDHERE with the process leader TID for this capture.
-- Only classify the mapping, and bucket anonymous mappings by their size.
WITH leaves AS (
    SELECT CASE
        WHEN lower(m.name) GLOB '*ntdll*' THEN 'ntdll'
        WHEN lower(m.name) GLOB '*libarm64ecfex*' THEN 'FEX'
        WHEN m.name GLOB '*libc.so' THEN 'libc'
        WHEN m.name GLOB '*[[]anon*' OR m.name='' THEN 'anonymous'
        WHEN m.name IS NULL THEN 'unresolved'
        ELSE 'other'
    END AS kind, (m.end - m.start) / 1024 AS size_kib
    FROM perf_sample s JOIN thread t USING(utid)
    LEFT JOIN stack_profile_callsite c ON c.id=s.callsite_id
    LEFT JOIN stack_profile_frame f ON f.id=c.frame_id
    LEFT JOIN stack_profile_mapping m ON m.id=f.mapping
    WHERE t.tid=TIDHERE
)
SELECT kind, CASE WHEN kind='anonymous' THEN size_kib ELSE 0 END AS KiB,
       count(*) AS hits
FROM leaves GROUP BY 1,2 ORDER BY hits DESC, kind, KiB;
