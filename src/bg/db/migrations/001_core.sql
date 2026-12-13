-- Static entities and event tables.

CREATE TABLE IF NOT EXISTS stations (
    station_id          text PRIMARY KEY,
    lat                 double precision NOT NULL,
    lon                 double precision NOT NULL,
    zone                text NOT NULL,
    n_chargers          integer NOT NULL CHECK (n_chargers >= 0),
    n_slots             integer NOT NULL CHECK (n_slots >= 0),
    partner_id          text NOT NULL,
    shelf_temp_offset_c double precision NOT NULL
);

CREATE TABLE IF NOT EXISTS drivers (
    driver_id          text PRIMARY KEY,
    segment            text NOT NULL CHECK (segment IN ('E_RICKSHAW', 'DELIVERY_2W')),
    home_station_id    text NOT NULL REFERENCES stations (station_id),
    shift_start_hour   double precision NOT NULL,
    shift_end_hour     double precision NOT NULL,
    typical_daily_km   double precision NOT NULL,
    swap_threshold_soc double precision NOT NULL,
    load_factor        double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS drivers_home_idx ON drivers (home_station_id);

CREATE TABLE IF NOT EXISTS batteries (
    battery_id      text PRIMARY KEY,
    chemistry       text NOT NULL,
    nominal_kwh     double precision NOT NULL,
    commissioned_at timestamptz NOT NULL,
    initial_soh_pct double precision NOT NULL
);

-- Swaps and charge sessions: no FKs to keep ingest independent of seeding order.
CREATE TABLE IF NOT EXISTS swaps (
    swap_id        text PRIMARY KEY,
    ts             timestamptz NOT NULL,
    station_id     text NOT NULL,
    driver_id      text NOT NULL,
    battery_in_id  text NOT NULL,
    soc_in         real NOT NULL,
    temp_in        real NOT NULL,
    battery_out_id text NOT NULL,
    soc_out        real NOT NULL,
    schema_version smallint NOT NULL
);
CREATE INDEX IF NOT EXISTS swaps_station_ts_idx ON swaps (station_id, ts DESC);
CREATE INDEX IF NOT EXISTS swaps_driver_ts_idx ON swaps (driver_id, ts DESC);
CREATE INDEX IF NOT EXISTS swaps_ts_idx ON swaps (ts DESC);

CREATE TABLE IF NOT EXISTS charge_sessions (
    session_id     text PRIMARY KEY,
    battery_id     text NOT NULL,
    station_id     text NOT NULL,
    charger_id     text NOT NULL,
    start_ts       timestamptz NOT NULL,
    end_ts         timestamptz NOT NULL,
    start_soc      real NOT NULL,
    end_soc        real NOT NULL,
    start_temp_c   real NOT NULL,
    max_temp_c     real NOT NULL,
    energy_kwh     real NOT NULL,
    avg_c_rate     real NOT NULL,
    schema_version smallint NOT NULL
);
CREATE INDEX IF NOT EXISTS charge_sessions_station_ts_idx ON charge_sessions (station_id, start_ts DESC);
CREATE INDEX IF NOT EXISTS charge_sessions_battery_ts_idx ON charge_sessions (battery_id, start_ts DESC);
