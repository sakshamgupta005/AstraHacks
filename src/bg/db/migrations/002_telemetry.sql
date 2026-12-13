-- Telemetry hypertable: 1-day chunks, dedupe on (battery_id, ts),
-- compression after 7 days, retention from TELEMETRY_RETENTION_DAYS (psql var).

CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS telemetry (
    battery_id     text NOT NULL,
    ts             timestamptz NOT NULL,
    soc_pct        real NOT NULL,
    voltage_v      real NOT NULL,
    current_a      real NOT NULL,          -- + discharge, - charge
    temp_c         real NOT NULL,
    bms_soh_pct    real NOT NULL,
    cycle_count    integer NOT NULL,
    state          text NOT NULL,
    station_id     text,
    vehicle_id     text,
    lat            double precision,
    lon            double precision,
    schema_version smallint NOT NULL,
    PRIMARY KEY (battery_id, ts)
);

SELECT create_hypertable('telemetry', by_range('ts', INTERVAL '1 day'), if_not_exists => TRUE);

-- Station-level queries (shelf time, temperatures per shop)
CREATE INDEX IF NOT EXISTS telemetry_station_ts_idx
    ON telemetry (station_id, ts DESC) WHERE station_id IS NOT NULL;

ALTER TABLE telemetry SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'battery_id',
    timescaledb.compress_orderby = 'ts DESC'
);
SELECT add_compression_policy('telemetry', INTERVAL '7 days', if_not_exists => TRUE);
SELECT add_retention_policy('telemetry', (:'retention_days' || ' days')::interval,
                            if_not_exists => TRUE);
