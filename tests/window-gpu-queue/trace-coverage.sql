SELECT
  (SELECT COUNT(*) FROM ftrace_event WHERE name='gpu_work_period') AS work_period_rows,
  (SELECT COUNT(*) FROM gpu_slice WHERE dur > 0) AS gpu_render_stage_rows,
  (SELECT GROUP_CONCAT(DISTINCT key) FROM args WHERE arg_set_id IN
      (SELECT arg_set_id FROM ftrace_event WHERE name='gpu_work_period')) AS work_period_keys;
