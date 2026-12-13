# Data contracts

Code: `src/bg/common/schemas.py` (pydantic v2). This file is the human-readable version.

Rules for every message:

- JSON, UTF-8, serialised with orjson.
- Carries `schema_version` (integer, currently `1`).
- All timestamps are **UTC**, ISO-8601 with offset (e.g. `2026-12-13T10:15:30Z`).
- Unknown fields are rejected (`extra="forbid"`), so typos fail loudly.
- Additive, optional fields may be added within a version. Anything else (rename, remove,
  change meaning or unit) is a new version and a new topic (`telemetry.v2`).

## BatteryTelemetry — topic `telemetry.v1`, key `battery_id`

| Field | Type | Unit | Notes |
|---|---|---|---|
| `schema_version` | int | – | `1` |
| `battery_id` | str | – | e.g. `BAT000123` |
| `ts` | datetime | UTC | reading time |
| `soc_pct` | float | % | 0–100 |
| `voltage_v` | float | V | pack terminal voltage |
| `current_a` | float | A | **+ = discharge (on the road), − = charge** |
| `temp_c` | float | °C | pack temperature |
| `bms_soh_pct` | float | % | BMS state-of-health estimate, 0–100 |
| `cycle_count` | int | – | full equivalent cycles so far |
| `state` | enum | – | `ON_VEHICLE`, `ON_SHELF`, `CHARGING`, `COOLING`, `FAULT` |
| `station_id` | str? | – | set when the pack is at a station |
| `vehicle_id` | str? | – | set when the pack is on a vehicle |
| `lat`, `lon` | float? | deg | only when `state = ON_VEHICLE` |
| `odometer_km` | float? | km | vehicle odometer; only when `state = ON_VEHICLE` (added Day 2, optional, backward compatible) |
| `chemistry` | str | – | `"LFP"` |
| `nominal_kwh` | float | kWh | pack nominal energy |

Validation: `lat`/`lon` must both be present or both absent, and only on a vehicle;
`station_id` and `vehicle_id` can't both be set.

Cadence: every 30 s per battery in realtime mode (phases spread evenly).

## SwapEvent — topic `swaps.v1`, key `station_id`

| Field | Type | Unit | Notes |
|---|---|---|---|
| `schema_version` | int | – | `1` |
| `swap_id` | str | – | `SWP-{seed}-{run start epoch}-{n}`: unique per run, identical when the same run is replayed |
| `ts` | datetime | UTC | |
| `station_id` | str | – | |
| `driver_id` | str | – | |
| `battery_in_id` | str | – | pack the driver **returned** |
| `soc_in` | float | % | SoC of the returned pack |
| `temp_in` | float | °C | temperature of the returned pack |
| `battery_out_id` | str | – | pack **handed over** to the driver |
| `soc_out` | float | % | SoC of the handed-over pack |

## ChargeSession — topic `charge_sessions.v1`, key `battery_id`

Emitted once, when a session ends (target reached or pack taken off the charger).

| Field | Type | Unit | Notes |
|---|---|---|---|
| `schema_version` | int | – | `1` |
| `session_id` | str | – | `CHG-{seed}-{run start epoch}-{n}`, same rule |
| `battery_id`, `station_id`, `charger_id` | str | – | |
| `start_ts`, `end_ts` | datetime | UTC | `end_ts ≥ start_ts` |
| `start_soc`, `end_soc` | float | % | |
| `start_temp_c`, `max_temp_c` | float | °C | `max_temp_c ≥ start_temp_c` |
| `energy_kwh` | float | kWh | energy into the pack |
| `avg_c_rate` | float | 1/h | (energy / nominal energy) / hours |

## Static entities (DB tables, seeded by `scripts/seed.py`)

**Station:** `station_id`, `lat`, `lon`, `zone`, `n_chargers`, `n_slots`, `partner_id`,
`shelf_temp_offset_c` (°C above ambient inside the shop).

**Driver:** `driver_id`, `segment` (`E_RICKSHAW` | `DELIVERY_2W`), `home_station_id`,
`shift_start_hour`, `shift_end_hour` (IST, end may be < start for overnight shifts),
`typical_daily_km`, `swap_threshold_soc` (%), `load_factor` (multiplier on Wh/km).

**Battery:** `battery_id`, `chemistry`, `nominal_kwh`, `commissioned_at`,
`initial_soh_pct`.

## Database mapping

| Message | Table | Dedupe key |
|---|---|---|
| BatteryTelemetry | `telemetry` (hypertable) | `(battery_id, ts)` |
| SwapEvent | `swaps` | `swap_id` |
| ChargeSession | `charge_sessions` | `session_id` |
