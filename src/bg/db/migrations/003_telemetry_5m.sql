-- 5-minute rollup per battery. Survives raw-telemetry retention.

CREATE MATERIALIZED VIEW IF NOT EXISTS telemetry_5m
WITH (timescaledb.continuous) AS
SELECT
    battery_id,
    time_bucket(INTERVAL '5 minutes', ts) AS bucket,
    avg(temp_c)    AS avg_temp_c,
    max(temp_c)    AS max_temp_c,
    min(soc_pct)   AS min_soc_pct,
    max(soc_pct)   AS max_soc_pct,
    avg(current_a) AS avg_current_a,
    count(*)       AS n_samples
FROM telemetry
GROUP BY battery_id, bucket
WITH NO DATA;

SELECT add_continuous_aggregate_policy('telemetry_5m',
    start_offset      => INTERVAL '3 days',
    end_offset        => INTERVAL '5 minutes',
    schedule_interval => INTERVAL '5 minutes',
    if_not_exists     => TRUE);
