-- Android KGSL work periods are UID-scoped, and can overlap across UIDs.
SELECT extract_arg(arg_set_id, 'gpu_id') AS gpu,
       extract_arg(arg_set_id, 'uid') AS uid,
       extract_arg(arg_set_id, 'start_time_ns') AS start_ns,
       extract_arg(arg_set_id, 'end_time_ns') AS end_ns,
       extract_arg(arg_set_id, 'total_active_duration_ns') AS active_ns
FROM ftrace_event
WHERE name = 'gpu_work_period'
  AND extract_arg(arg_set_id, 'gpu_id') = __GPU_ID__
  AND extract_arg(arg_set_id, 'uid') IN (__UIDS__)
ORDER BY start_ns, end_ns, uid;
