-- System counters, never process-local. PSI is cumulative, in nanoseconds
-- when the counter track unit is ns. Verify reported units before conversion.
WITH points AS (
    SELECT t.name, t.unit, t.id, ts, value,
           lag(value) OVER (PARTITION BY t.id ORDER BY ts) AS prior
    FROM counter c JOIN counter_track t ON c.track_id=t.id
    WHERE t.name GLOB 'psi.*'
)
SELECT name,unit,count(*) AS samples,max(ts)-min(ts) AS window_ns,
       min(value-prior) AS min_step,max(value)-min(value) AS delta
FROM points GROUP BY id ORDER BY name;
