# Architecture (deep dive)

The one-page version is in the [README](../README.md#3-architecture). This document explains
each component, how data flows, and the design limits we know about.

## 1. Components

### 1.1 Simulator (`src/bg/sim`)

A synthetic Delhi: ~300 stations, ~18.5k drivers, 50k batteries (ratios from Battery
Smart's public figures: ~270k batteries : ~100k drivers : ~1,600 stations).

- **State is arrays, not objects.** Every battery property (SoC, temperature, state,
  station, ageing) is one numpy array of length N. One physics step is a handful of
  vectorised operations over all 50k batteries (~milliseconds).
- **Discrete events are rare and handled in Python.** Swaps (~0.5/s at 50k) and
  charge starts/ends are looped over individually; they touch a few batteries each.
- **Modules:**
  - `weather.py` — Delhi monthly mean max/min (approx IMD normals) with a daily sine curve.
  - `battery_physics.py` — pure, vectorised step functions: open-circuit voltage, terminal
    voltage, SoC change on the road and on the charger, temperature relaxation.
  - `aging_truth.py` — the hidden ground-truth degradation model (calendar + cycle ageing),
    also split by bucket (road / charger / shelf) so Day 2 can score the ledger.
  - `stations.py`, `drivers.py` — generate static entities and hold per-station inventory.
  - `world.py` — owns the arrays and advances time.
  - `policies/` — the station charging policy interface, the `baseline` policy ("how
    shops work today") and the `scheduler` (just-in-time charging from yesterday's demand
    per station and hour; overnight it charges backwards from opening).
  - Stations are open 08:00–22:00 (`stations.open_hour_local` / `close_hour_local`).
    Closed means no swaps. Baseline staff plug packs in only while open; a session that
    is running at closing finishes unattended.
  - `runner.py` — CLI that runs the world in `realtime` or `fast-forward` mode and publishes
    to Redpanda.
- **Determinism.** One seed (`config/sim.yaml`) drives a single `numpy.random.Generator`.
  Same seed + same config ⇒ same world and same event IDs, so re-running a fast-forward is
  idempotent in the DB.

**Modes**

| Mode | Tick | Telemetry cadence | Clock | Use |
|---|---|---|---|---|
| `realtime` | 1 s | 30 s per battery, phases spread evenly so load is flat | wall clock (UTC now) | throughput demo, load check |
| `fast-forward` | 30 s | 300 s per battery (configurable) | starts at `fast_forward.start` in sim.yaml | build days/weeks of history |

Fast-forward uses a coarser telemetry cadence on purpose: 50k batteries × 30 s for a week is
~1 billion rows, far beyond a laptop. Swaps and charge sessions are always emitted in full.

### 1.2 Battery physics (simple, documented)

All constants are in `config/params.yaml`.

- **On the vehicle:** energy used = km × Wh/km(segment) × driver load factor.
  ΔSoC = −energy / pack energy. Current = power / terminal voltage (positive = discharge).
- **Temperature (everywhere):** a lumped thermal model. Joule heat I²R (plus charger losses
  while charging) warms the pack; it relaxes exponentially toward its surroundings with time
  constant τ. We use the exact exponential solution, so it is stable for any tick length:
  `T_eq = T_env + P_heat·τ / C_th`, `T ← T_eq + (T − T_eq)·exp(−dt/τ)`.
- **On the shelf:** current 0, so T relaxes toward shelf temperature
  (ambient + station offset).
- **Charging:** constant-current at the policy's C-rate, tapering linearly above a
  configurable SoC (a crude CC-CV), with a charge efficiency.
- **Voltage:** a piecewise-linear LFP open-circuit-voltage curve minus I·R.

### 1.3 Ageing truth

The full model of **Schimpe et al. 2018** (J. Electrochem. Soc. 165 A181; LFP/graphite
3 Ah cells; parameters in `params.yaml`, each with its table/equation number). Capacity
loss is a fraction of capacity, reported ×100 as SoH points. Eq. 23 is integrated in the
rate-based form of Eq. 24, per cell (pack current and Ah ÷ `pack.cells_parallel`, ADR 005):

- **Calendar** `ΔQ = k_Cal(T,SoC) · (√(τ+dt) − √τ)`, τ = pack age in hours, with
  `k_Cal = k_ref · e^{−Ea/R (1/T − 1/T_ref)} · [e^{αF/(R T_ref)(Ua,ref − Ua(SoC))} + k0]`
  (Eq. 9). Ua is the graphite anode potential (Eq. A1) at x_a linear in SoC (Eq. A2).
  At equal temperature, 100 % SoC ages 2.3–3.3× faster than a 20–30 % returned SoC.
- **Cycle, high temperature** `k_HT(T) · Δ√φ_Tot`, φ_Tot = |Ah| throughput (Eq. 15).
- **Cycle, low temperature** `k_LT(T, I_Ch) · Δ√φ_Ch`, charge Ah only; grows when colder
  and with charge current (Eqs. 16–18).
- **Cycle, low temperature at high SoC** `k_LTHS(T, I_Ch, SoC) · Δφ_Ch`, only above 82 %
  SoC (Eq. 21). Both low-temperature terms are tiny at Delhi temperatures.
- Depth of discharge is **not** an input: the paper found no correlation with it.

Every increment is also added to a bucket by battery state at that moment: ON_VEHICLE →
road, CHARGING → charger, ON_SHELF/COOLING → shelf. Snapshots go to `data/truth/*.npz`, never
to the DB tables the ledger reads, so the ledger can't "peek".

The BMS SoH in telemetry is `initial SoH − true loss + noise`, like a real BMS estimate.

### 1.4 Queue (Redpanda)

| Topic | Partitions | Key | Retention |
|---|---|---|---|
| `telemetry.v1` | 12 | `battery_id` | 24 h (it is in Timescale after ingest) |
| `swaps.v1` | 3 | `station_id` | 7 d |
| `charge_sessions.v1` | 3 | `battery_id` | 7 d |

The version is in the topic name: a breaking schema change gets a new topic (`telemetry.v2`)
and both run side by side during migration.

### 1.5 Ingest workers (`src/bg/ingest`)

One generic batching consumer (`consumer.py`) is reused for each stream:

1. `getmany()` from Kafka until **5,000 messages or 500 ms** (env-configurable).
2. Decode with orjson, validate with pydantic (bad messages are counted and skipped, never
   crash the worker).
3. Drop in-batch duplicates on `(battery_id, ts)`.
4. **Telemetry:** `COPY` into a temp staging table, then
   `INSERT INTO telemetry SELECT … ON CONFLICT (battery_id, ts) DO NOTHING`. One round trip
   per batch, idempotent.
5. **Redis:** pipelined `HSET battery:{id}` plus shelf sorted-set updates (below).
6. **Commit offsets only after both writes succeed** → at-least-once delivery, made
   effectively-once by the dedupe.

Live stats (`ingest:stats:{worker}` hashes, 10 s TTL) carry msgs/s, totals, batch latency
p50/p95, offset lag (messages) and time lag (commit time − Kafka timestamp of the
*oldest* message in the batch, i.e. worst end-to-end delay). Every batch is also pushed to a
capped Redis list (`ingest:batches`) for the load check.

**Redis layout**

| Key | Type | Content |
|---|---|---|
| `battery:{id}` | hash | latest telemetry fields |
| `station:{id}:shelf` | sorted set | battery IDs at the station (ON_SHELF / CHARGING / COOLING), score = SoC |
| `ingest:stats:{worker}` | hash | live worker counters |
| `ingest:batches` | list | one entry per batch: time, write latency, size, time lag (capped) |

When a battery leaves a station (state becomes ON_VEHICLE or its station changes) it is
removed from the old station's set. The worker remembers each battery's last station in
memory; after a restart it reads it back from the `battery:{id}` hash.

### 1.6 TimescaleDB

- `telemetry`: hypertable on `ts`, 1-day chunks, primary key `(battery_id, ts)` (the dedupe
  key), compression after 7 days segmented by `battery_id`, retention policy from
  `TELEMETRY_RETENTION_DAYS` (default 90).
- `telemetry_5m`: continuous aggregate per battery per 5 min (avg temp, min/max SoC, avg
  current, sample count), refreshed every 5 minutes. Kept after raw rows expire.
- `swaps`, `charge_sessions`: plain tables with time and entity indexes.
- `stations`, `drivers`, `batteries`: static entities.
- No foreign keys from `telemetry` to `batteries`: FK checks on a high-rate hypertable cost
  throughput, and telemetry may legitimately arrive before seeding. Integrity is checked in
  analytics instead.

Migrations are plain SQL in `src/bg/db/migrations/`, applied in order by a one-shot
`migrate` container on `make up` and recorded in `schema_migrations`.

### 1.7 API

FastAPI with an asyncpg pool and an async Redis client created in the app lifespan.
Day 1 routes: `/health`, `/stats/ingest`, `/batteries/{id}`, `/stations/{id}/shelf`.
Day 2 routes (`api/routes/ledger.py`): `/ledger/batteries/{id}`, `/ledger/summary`,
`/scores/drivers/{id}`, `/scores/stations/{id}`, `/stations/leaderboard?zone=`,
`/rm/visit-list?zone=&n=`. Periods end at the latest ledger window and span `days`.

### 1.8 Damage ledger (`src/bg/ledger`) — Day 2

The ledger turns telemetry into "who caused which wear", in SoH points, ₹ and days of life.

1. **Intervals.** Every two consecutive samples of a battery form an interval. Its bucket
   comes from the state at the start: ON_VEHICLE → road, CHARGING → charger,
   ON_SHELF/COOLING → shelf.
2. **Estimator** (`estimator.py`, ADR-004). Fade comes from observables only: SoC, pack
   temperature, Ah from the SoC change, C-rate, time and pack age. Calendar fade is
   `k(T,SoC) dt / (2 √age)`; cycle fade is `k · FEC · e^{b(T−25)} · f(C) · √(365 d/age)`
   (a DoD factor exists behind a flag, off).
   It has its own parameters, deliberately different from the simulator's truth.
3. **Attribution** (`attribution.py`). Each interval is priced twice: as it happened, and
   under a reference behaviour. Avoidable = actual − reference. It is split into reason
   codes by changing one thing at a time, so `unavoidable + Σ reasons = total` exactly.

   | bucket | reference | reasons → owner |
   |---|---|---|
   | road | same km, rated Wh/km for the segment (SoC ≥ 20 % only if the DoD flag is on) | OVERLOAD (DEEP_DISCHARGE, off) → driver |
   | charger | T ≤ max(35 °C, ambient + 12 °C), C ≤ 0.5 | HOT_CHARGE → shop, FAST_CHARGE → policy |
   | shelf | T ≤ ambient + normal post-charge heat; after 1 h full, wait at 30 % SoC | HOT_SHELF → shop, FULL_DWELL → policy |

   The unavoidable part is owned by `environment`. ₹ = fade / 20 % × pack cost.
4. **Owners.** The driver comes from the swap log (who was handed the pack, looked up at
   the interval start). The shop is the station in the telemetry. The policy is the
   active charging policy's name. Km come from the vehicle odometer in telemetry
   (`odometer_km`, added Day 2), with Wh / rated Wh/km as a fallback.
5. **Worker** (`worker.py`). Batteries are split into 12 contiguous id ranges, each with
   its own watermark in `ledger_watermark`. A step takes one 1-hour window once
   telemetry is complete past it (latest ts − 10 min lateness). It reads the window plus a
   3-hour lookback and books only intervals that *end* inside the window. In one
   transaction it deletes and re-inserts the window's rows and advances the watermark.
   Re-running a window is idempotent, and windows add up exactly to a single pass (both
   tested). Rows go to the `wear_ledger` hypertable, with daily continuous aggregates per
   battery, station and driver (real-time aggregation on).
6. **Scores** (`scores.py`). Drivers are compared within segment × week × ambient band ×
   pack-SoH band (groups under 20 fall back to coarser keys). Ratio = avoidable wear per km
   / peer median. Gentle km = km × (1 − avoidable/road wear); coins = gentle km × rate.
   Shops are compared within zone × week: care = clip(1 − shop wear per swap / zone
   median, 0, 1); bonus = swaps × care × rate.

The ledger never imports `bg.sim`. It never reads the ageing truth or the per-driver and
per-shop behaviour columns the seed script writes (`load_factor`, `swap_threshold_soc`,
`shelf_temp_offset_c`). `tests/test_ledger.py` checks this. Ambient temperature comes
from `bg.common.weather`, which stands in for a public weather feed.

## 2. Data flow for one reading

### System overview (Day 4 review)

```mermaid
flowchart LR
    subgraph Sim["Simulator (one writer of the world)"]
        W[World: drivers, packs, stations] --> F[Fleet events: commission / PULL_FOR_SERVICE / retire]
        W --> N[Nudges + partial-pack offer]
        W --> P[Planner bg.scheduler.core]
    end
    W -- telemetry, swaps, sessions --> K[(Redpanda)]
    K --> I[Ingest workers]
    I --> T[(TimescaleDB)]
    I --> R[(Redis live state)]
    T --> L[Wear ledger hourly] --> T
    R --> A[FastAPI /v1]
    T --> A
    A -- fleet commands --> R -- fleet:commands --> W
    W -- fleet_events, batteries.status --> T
    A --> WS[Live map WS: compact district frames]
    A --> V[Driver / shop / company views + capacity advisor]
    P -. same planner .- A
```

### One reading

```mermaid
sequenceDiagram
    participant B as Battery (sim)
    participant K as Redpanda telemetry.v1
    participant W as Ingest worker
    participant T as TimescaleDB
    participant R as Redis
    B->>K: produce(key=battery_id, JSON v1)
    W->>K: getmany (≤5k msgs or 500 ms)
    W->>W: validate + in-batch dedupe
    W->>T: COPY → staging; INSERT … ON CONFLICT DO NOTHING
    W->>R: pipeline HSET battery:{id}, ZADD/ZREM station shelf
    W->>K: commit offsets
```

## 3. Failure modes

| Failure | Effect | Recovery |
|---|---|---|
| Worker crash mid-batch | Batch not committed | Re-delivered; DB dedupe drops repeats |
| DB down | Worker retries the batch with backoff; lag grows in Redpanda | Catches up when DB returns |
| Redis down | Live state stale | Batch retried; history is unaffected once both succeed |
| Bad message | Counted in `invalid_total`, skipped | Visible in `/stats/ingest` |
| Rebalance | Partitions move between workers | Last-station cache is rebuilt from Redis |

## 4. Known limits (Day 1)

- Drivers' positions are a random walk inside the Delhi bounding box; no road network.
- Swaps are instant (no travel time to the station, no queue at the counter).
- One pack size for both segments.
- Weather is one city-wide value per tick.
