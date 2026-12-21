-- Replace 8385 with the game PID from this capture.
WITH categories AS (
SELECT t.tid, CASE
 WHEN lower(m.name) GLOB '*libgstvideo*' THEN 'gstvideo'
 WHEN lower(m.name) GLOB '*libgststratos*' THEN 'stratos'
 WHEN lower(m.name) GLOB '*libgstreamer*' THEN 'gstreamer'
 WHEN lower(m.name) GLOB '*libarm64ecfex*' THEN 'FEX'
 WHEN lower(m.name) GLOB '*vulkan*' THEN 'vulkan'
 WHEN lower(m.name) GLOB '*vkd3d*' OR lower(m.name) GLOB '*d3d12core*' THEN 'vkd3d'
 WHEN lower(m.name) GLOB '*ntdll*' THEN 'ntdll'
 WHEN lower(m.name) GLOB '*wine*so' THEN 'wine-unix'
 WHEN lower(m.name) GLOB '*libc.so' THEN 'libc'
 WHEN m.name GLOB '*[[]anon*' OR m.name='' THEN 'anonymous'
 WHEN m.name IS NULL THEN 'unresolved'
 ELSE 'other' END AS kind
FROM perf_sample s JOIN thread t USING (utid) JOIN process p USING (upid)
LEFT JOIN stack_profile_callsite c ON c.id=s.callsite_id
LEFT JOIN stack_profile_frame f ON f.id=c.frame_id
LEFT JOIN stack_profile_mapping m ON m.id=f.mapping WHERE p.pid=8385)
SELECT kind, COUNT(*) AS hits, COUNT(DISTINCT tid) AS threads, SUM(tid=8385) AS main FROM categories
GROUP BY kind ORDER BY hits DESC;
