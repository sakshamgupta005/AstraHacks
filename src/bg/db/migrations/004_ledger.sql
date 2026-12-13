-- Day 2: damage ledger.

-- Vehicle odometer on telemetry (optional field added to BatteryTelemetry v1).
ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS odometer_km double precision;

-- One row per (battery, ledger window, bucket, owner, reason, context). The worker
-- replaces a window's rows for its battery range in one transaction (idempotent).
CREATE TABLE IF NOT EXISTS wear_ledger (
    battery_id     text NOT NULL,
    interval_start timestamptz NOT NULL,   -- ledger window start
    interval_end   timestamptz NOT NULL,   -- ledger window end
    bucket         text NOT NULL CHECK (bucket IN ('road', 'charger', 'shelf')),
    owner_type     text NOT NULL CHECK (owner_type IN ('driver', 'shop', 'policy', 'environment')),
    owner_id       text,                   -- driver_id / station_id / policy name; NULL for environment
    reason_code    text NOT NULL,          -- UNAVOIDABLE or an avoidable reason code
    wear_pct       double precision NOT NULL,   -- SoH percentage points
    avoidable_pct  double precision NOT NULL,
    rupees         double precision NOT NULL,
    station_id     text,                   -- context: where the pack was (charger/shelf)
    driver_id      text,                   -- context: who held it (road)
    km             double precision NOT NULL DEFAULT 0,  -- on UNAVOIDABLE road rows only
    ambient_x_km   double precision NOT NULL DEFAULT 0,  -- for km-weighted ambient
    soh_x_km       double precision NOT NULL DEFAULT 0,  -- for km-weighted pack SoH
    n_intervals    integer NOT NULL
);
SELECT create_hypertable('wear_ledger', by_range('interval_start', INTERVAL '7 days'),
                         if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS wear_ledger_battery_idx ON wear_ledger (battery_id, interval_start DESC);
CREATE INDEX IF NOT EXISTS wear_ledger_station_idx ON wear_ledger (station_id, interval_start DESC)
    WHERE station_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS wear_ledger_driver_idx ON wear_ledger (driver_id, interval_start DESC)
    WHERE driver_id IS NOT NULL;

-- Per-partition watermark: everything before processed_until is in wear_ledger.
CREATE TABLE IF NOT EXISTS ledger_watermark (
    ns              text NOT NULL,          -- worker namespace (tests use their own)
    partition_id    integer NOT NULL,
    battery_lo      text NOT NULL,          -- inclusive battery_id range
    battery_hi      text NOT NULL,
    processed_until timestamptz NOT NULL,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (ns, partition_id)
);

-- Daily rollups. Real-time aggregation on, so fresh ledger rows show up immediately.
CREATE MATERIALIZED VIEW IF NOT EXISTS ledger_daily_battery
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(INTERVAL '1 day', interval_start) AS day,
       battery_id, bucket, owner_type, reason_code,
       sum(wear_pct) AS wear_pct, sum(avoidable_pct) AS avoidable_pct, sum(rupees) AS rupees
FROM wear_ledger
GROUP BY day, battery_id, bucket, owner_type, reason_code
WITH NO DATA;

CREATE MATERIALIZED VIEW IF NOT EXISTS ledger_daily_station
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(INTERVAL '1 day', interval_start) AS day,
       station_id, bucket, owner_type, reason_code,
       sum(wear_pct) AS wear_pct, sum(avoidable_pct) AS avoidable_pct, sum(rupees) AS rupees
FROM wear_ledger
WHERE station_id IS NOT NULL
GROUP BY day, station_id, bucket, owner_type, reason_code
WITH NO DATA;

CREATE MATERIALIZED VIEW IF NOT EXISTS ledger_daily_driver
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(INTERVAL '1 day', interval_start) AS day,
       driver_id, reason_code,
       sum(wear_pct) AS wear_pct, sum(avoidable_pct) AS avoidable_pct, sum(rupees) AS rupees,
       sum(km) AS km, sum(ambient_x_km) AS ambient_x_km, sum(soh_x_km) AS soh_x_km
FROM wear_ledger
WHERE driver_id IS NOT NULL
GROUP BY day, driver_id, reason_code
WITH NO DATA;

SELECT add_continuous_aggregate_policy(v::regclass, start_offset => INTERVAL '30 days',
       end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '1 hour',
       if_not_exists => TRUE)
FROM unnest(ARRAY['ledger_daily_battery', 'ledger_daily_station', 'ledger_daily_driver']) AS v;
