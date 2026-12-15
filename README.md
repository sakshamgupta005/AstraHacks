# Battery Guardian

Backend for **Battery Guardian**, an entry for HackSmart 2.0 (Battery Smart × Geek Room).
Offline final: 6–7 Feb 2027, Gurugram.

> Status: **Day 1 of 5** (foundation). See [`docs/progress.md`](docs/progress.md) for what
> works today and the measured numbers.

---

## 1. The problem

Battery Smart runs India's largest battery-swapping network for e-rickshaws and delivery
2-wheelers: about 1,600 stations, 270k+ IoT batteries, and partner-run kirana-style shops.
Drivers don't own batteries. They swap a drained pack for a charged one in about 2 minutes.
The biggest cost in this model is **batteries wearing out** (depreciation).

A battery's life gets spent in three places:

| Bucket | Where | Avoidable wear comes from | Who controls it |
|---|---|---|---|
| **Road** | On the vehicle | Deep drains, overloading, hard driving | Driver |
| **Charger** | On the shop's charger | Charging a pack that's still hot; charging faster than needed | Shop (partner) |
| **Shelf** | Sitting full in the shop | High state of charge (SoC) × high temperature = calendar ageing | Shop + environment |

Shelf wear is the sneakiest: a full pack sitting in a 40 °C shop in May ages even though
nobody is using it. It is pure waste.

## 2. The solution

Battery Guardian turns battery telemetry into money-denominated decisions:

1. **Damage ledger.** Splits each battery's wear between road, charger and shelf, and
   attributes it to the driver, the shop, or the environment (heat nobody could avoid).
2. **Automatic charger rules.**
   - *Cool-down lock*: don't start charging a pack that came back hot.
   - *Just-in-time charging*: packs reach 100 % just before forecast demand, instead of
     sitting full for hours, while always keeping a **safety buffer** of full packs. It
     never strands more drivers than today's charging does.
3. **Scores.**
   - *Shop bonus* = swaps × care-per-swap. Volume counts, but sloppiness can't win.
   - *Driver coins*: "gentle kilometres" earn coins toward free swaps. More gentle km means
     more coins, so driving more is never punished. **Not a battery-savings lever:**
     drivers cause ~0.4 % of wear (`docs/savings.md` §5). Coins are for engagement,
     partner revenue and closure notifications, not a forecast or wear lever.
4. **Company dashboard.** Stations ranked by rupees of battery life wasted, with the cause
   and the fix, plus a weekly visit list for relationship managers (RMs).

Published research on degradation-aware swap-station scheduling reports roughly 7–30 % less
wear than naive charging. Our pitch estimate is ~₹7–18 crore/yr across the fleet; every
number behind it lives in `config/params.yaml` with a source (see §9).

## 3. Architecture

```mermaid
flowchart LR
    subgraph Edge["Batteries & stations (synthetic today)"]
        SIM["Simulator<br/>50k batteries, numpy-vectorised<br/>realtime | fast-forward"]
    end

    subgraph Queue["Redpanda (Kafka API)"]
        T1[["telemetry.v1<br/>12 partitions, key=battery_id"]]
        T2[["swaps.v1"]]
        T3[["charge_sessions.v1"]]
    end

    subgraph Ingest["Ingest workers (stateless, consumer groups)"]
        IT["telemetry consumer<br/>batch 5k msgs / 500 ms<br/>COPY + dedupe"]
        IS["swaps consumer"]
        IC["charge-session consumer"]
    end

    subgraph Store["Storage"]
        TS[("TimescaleDB<br/>telemetry hypertable<br/>swaps, charge_sessions<br/>5-min continuous aggregate")]
        RD[("Redis<br/>battery:{id} live hash<br/>station shelf sorted sets<br/>ingest stats")]
    end

    subgraph Brains["Analytics workers (Day 2-3)"]
        LG["Ledger worker<br/>road / charger / shelf wear"]
        FC["Forecast worker<br/>packs needed per station-hour"]
        SC["Scheduler worker<br/>cool-down lock, JIT, safety buffer"]
    end

    API["FastAPI"]
    UI["Dashboards (later, separate repo)"]

    SIM --> T1 & T2 & T3
    T1 --> IT
    T2 --> IS
    T3 --> IC
    IT --> TS & RD
    IS --> TS
    IC --> TS
    TS --> LG & FC
    RD --> SC
    FC --> SC
    LG --> TS
    SC -. "charge commands (Day 3)" .-> SIM
    TS --> API
    RD --> API
    API --> UI
```

Key ideas:

- **The queue decouples producers from storage.** Batteries keep reporting even if the DB
  is slow; workers catch up from the log.
- **Keyed by `battery_id`.** All messages for one battery land on one partition, so they
  arrive in order at one worker. That makes live state updates simple and lets us scale
  by adding partitions and workers.
- **Two stores, two jobs.** TimescaleDB keeps history (for the ledger and forecasts);
  Redis keeps "what is true right now" (for the API and the scheduler).
- **Hidden ground truth.** The simulator keeps its own degradation model
  (`aging_truth.py`) that the ledger never sees. On Day 2 we check whether the ledger
  recovers it.

Deeper detail: [`docs/architecture.md`](docs/architecture.md).

## 4. Tech stack

| Choice | Why |
|---|---|
| Python 3.12 + **uv** | One language end to end; uv makes installs fast and reproducible (`uv.lock`). |
| **numpy** | 50k batteries as arrays, not objects: one physics step is a few vector ops. |
| **pydantic v2** + **orjson** | Typed, versioned data contracts with fast JSON. |
| **Redpanda** | Kafka-compatible queue in one container, no ZooKeeper/JVM; same client code as Kafka ([ADR-001](docs/decisions/001-redpanda-vs-kafka.md)). |
| **aiokafka** | Async Kafka producer/consumer that fits the asyncio workers. |
| **TimescaleDB** (Postgres 16) | Time-series hypertables, compression, retention and continuous aggregates, while staying plain SQL ([ADR-002](docs/decisions/002-timescaledb.md)). |
| **asyncpg** with `COPY` | Fastest way to bulk-load rows into Postgres from Python. |
| **Redis** | Sub-millisecond live state (latest reading per battery, shelf inventory per station). |
| **FastAPI** + uvicorn | Typed async API with free OpenAPI docs. |
| **ruff**, **pytest** | Lint/format and tests, fast enough to run on every change. |
| Docker Compose + Makefile | One command brings the whole stack up on a laptop. |

## 5. Data contracts

All messages are JSON, carry `schema_version`, and use UTC ISO-8601 timestamps
([ADR-003](docs/decisions/003-json-now-protobuf-later.md)). Full field tables:
[`docs/data-contracts.md`](docs/data-contracts.md). Code: `src/bg/common/schemas.py`.

| Message | Topic | Key | One line |
|---|---|---|---|
| `BatteryTelemetry` | `telemetry.v1` | `battery_id` | Every 30 s per battery: SoC, V, I, temp, BMS SoH, cycles, state, where it is. |
| `SwapEvent` | `swaps.v1` | `station_id` | A driver returned one pack and took another. |
| `ChargeSession` | `charge_sessions.v1` | `battery_id` | One completed charge: start/end SoC and temperature, energy, average C-rate. |
| `Station`, `Driver`, `Battery` | (DB tables) | – | Static entities, seeded once. |

Sign convention: `current_a` is **positive when discharging** (on the road) and
**negative when charging**.

## 6. Scaling story

**Target:** ingest keeps up with everything 50k batteries offer (**1,667 msgs/s**, one
report every 30 s) with lag < 5 s, plus ≥ 3× burst headroom. (An earlier "1,700/s" figure
was a rounding slip in the original spec.)

How it holds:

- `telemetry.v1` has **12 partitions** keyed by `battery_id`. One ingest worker can own
  all 12; add workers to the same consumer group and Redpanda rebalances partitions
  between them. Workers are stateless (their only state is a cache they can rebuild).
- Workers batch **5,000 messages or 500 ms**, whichever comes first, and write each batch
  with one `COPY` into a staging table plus one `INSERT … ON CONFLICT DO NOTHING`. That
  makes ingest idempotent (re-delivery after a crash is harmless) and cheap per row.
- Redis updates are pipelined per batch.

**Growing to 270k batteries / multiple states** (~9,000 msgs/s, ~780M rows/day):

| Pressure | Lever |
|---|---|
| Queue throughput | More partitions (e.g. 48–96), one topic per region if needed; Redpanda scales per core. |
| Ingest CPU | More stateless workers in the consumer group (horizontal). |
| DB write volume | Daily chunks, batched COPY; a dedicated Timescale node, or one DB per region. |
| DB storage | Native compression after 7 days (typically 10×+ on this kind of data); a retention policy drops raw rows after N days while the 5-min aggregate is kept. |
| Live state | Redis Cluster, sharded by key hash (`battery:{id}` spreads naturally). |
| Analytics | Ledger/forecast workers partition by station or region and read aggregates, not raw rows. |
| Wire format | JSON → Protobuf (ADR-003) when bandwidth matters. |

## 7. Five-day roadmap

1. **Day 1 — foundation.** Architecture, data contracts, 50k-battery simulator,
   queue → Timescale/Redis ingest, minimal API, load check.
2. **Day 2 — damage ledger and scores.** Road / charger / shelf attribution per battery,
   per driver, per station. Shop score = swaps × care-per-swap; driver gentle-km coins.
   Validate the ledger against `aging_truth`.
3. **Day 3 — forecast and scheduler.** Per-station packs needed per hour (from swap
   history plus live SoC/location). Charging scheduler: cool-down lock, just-in-time
   charging, safety buffer. Compare against the baseline policy in the sim.
4. **Day 4 — full API and savings.** Shop view, driver view, company view, RM visit list;
   savings calculator with every assumption shown; load test at 50k live.
5. **Day 5 — polish and demo.** Cleanup, docs, a basic dashboard with a live counter,
   and a demo replay mode that takes field-measured parameters (shelf temp, dwell times,
   rush hours) from `params.yaml`.

## 8. How to run it

Prerequisites: Docker Desktop (give it **≥ 6 GB RAM**; on Windows use the WSL2 backend),
[uv](https://docs.astral.sh/uv/), and GNU make (Windows: `winget install ezwinports.make`,
or run the commands from the Makefile by hand).

```bash
cp .env.example .env        # defaults work as-is
make up                     # Redpanda, TimescaleDB, Redis; creates topics, runs migrations
make seed                   # writes stations / drivers / batteries to the DB
make ingest                 # terminal 1: ingest workers (telemetry + swaps + sessions)
make sim                    # terminal 2: realtime simulator, 50k batteries
make api                    # terminal 3: API on http://localhost:8000/docs
make test                   # unit tests (+ integration test if the stack is up)
make loadcheck              # Day 1 acceptance test (10 min sustained + 60 s 3x burst)
make lint
make down                   # stop everything (volumes are kept)
```

Fast-forward a week of history into the DB:

```bash
uv run python -m bg.sim.runner --mode fast-forward --days 7
```

Damage ledger (Day 2):

```bash
uv run python -m bg.ledger.worker            # keeps wear_ledger up to date with telemetry
uv run python scripts/proof_run.py --seed 1042 --batteries 20000 --days 14   # proof run
uv run python scripts/proof_eval.py data/proof/seed1042                      # grade it
python scripts/make_figures.py data/proof/seed1042 docs/figures  # any Python with matplotlib
```

Useful URLs: API docs <http://localhost:8000/docs>, Redpanda console
<http://localhost:8080>.

### Run the demo in one command

```bash
docker compose -p bg-demo --profile app up -d --build --wait     # or: make demo
```

This builds the images and starts Redpanda, TimescaleDB and Redis. It creates the topics, runs
the migrations and seeds a demo world (50k packs, 26 h of simulated history). It then starts
ingest, the wear ledger, the scheduler, the data-source worker and the API, each with a
healthcheck. Cold start from nothing (`docker compose -p bg-demo --profile app --profile sim down -v`, then `up`): **155 s** until every service is healthy (measured 14 Dec 2026, 12-core laptop, Docker 8 GB, image layers cached; the 26 h history takes 123 s of that). Ingest then needs about 4 more minutes to drain the 2.7M history messages. Until it has, `/v1/stats/live` shows a large `ledger_lag_s`.

- API and OpenAPI: <http://localhost:8000/docs>. Keys go in `X-API-Key`: `demo-shop`, `demo-driver`, `demo-company`.
- Views: `/v1/shop/stations/STN0012`, `/v1/driver/DRV000001`, `/v1/company/stations`.
- Live map feed: `ws://localhost:8000/v1/live/ws?api_key=demo-company`. Counters: `/v1/stats/live`.
- Live data: `make demo-live` adds the 50k realtime simulator (`SIM_MINUTES`, default 10) and prints sustained numbers.
- Speed: `POST /v1/sim/clock {"speed": 60}` changes the sim speed.
- Data sources: `POST /v1/sources/fleetx {"active": true}` switches on the external feed. `python scripts/foreign_feed.py` produces one.
- Ports clash with the dev stack? Set `API_PORT`, `PG_PORT`, `REDIS_PORT`, `KAFKA_PORT`.
- Stop: `docker compose -p bg-demo --profile app --profile sim down` (add `-v` to wipe the data).

Field profile replay (no Docker needed):

```bash
make demo-replay STATION=STN0012 PROFILE=profiles/field_template.yaml
```

## 9. Honesty & data

- **All data is synthetic.** We have no Battery Smart data and we scrape nothing. The
  simulator produces data in the same *shape* Battery Smart batteries report (SoC,
  voltage, current, temperature, BMS SoH, cycle count, state, location).
- **Every physical or behavioural number lives in `config/params.yaml`** as
  `value` + `unit` + `source`. The source starts with what kind of number it is:
  - `lab paper: …` — taken from (or fitted to) published lab ageing data;
  - `approx …` — rough public figures (e.g. IMD climate normals) to be replaced with
    official data;
  - `assumption: …` — our guess, with the reason;
  - `field-measured: …` — measured at a real Battery Smart station. **There are none
    yet.** A test fails if anything is labelled field-measured before we have the data.
  - `Schimpe et al. 2018 JES 165 A181, Table IV / Eq. N` — the hidden ageing truth,
    checked against the paper itself (open access; in `docs/papers/`). Every `aging.*`
    value must carry this source (a test checks it).
  - `driver reviews …` — read from public app reviews; still to verify in the app
    (station opening hours).
- **The model assumes LFP cells. Battery Smart's pack chemistry is unconfirmed; if their
  packs are NMC, the ageing model must be re-parameterised.** The cell-to-pack scaling
  (17P16S of 3 Ah cells) is also our assumption (ADR 005).
- Nothing invented may ever be labelled "measured". The savings estimate must stay
  traceable to these sources.

## 10. Repo map

```
config/       sim.yaml (world size, seeds), params.yaml (physics/behaviour + sources)
docs/         architecture, data contracts, ADRs, progress log
src/bg/
  common/     schemas, config loader, logging, id helpers, weather feed
  sim/        world, stations, drivers, battery physics, ageing truth, policies, runner
  ingest/     Kafka consumers and DB/Redis writers
  db/         SQL migrations (run automatically by `make up`)
  api/        FastAPI app (live state, ledger, scores, RM visit list)
  ledger/     wear estimator, attribution, engine, scores, DB worker (Day 2)
  forecast/ scheduler/   Day 3 placeholders
scripts/      seed.py, loadcheck.py, proof_run.py / proof_eval.py / make_figures.py (Day 2)
tests/
```

The frontend is built separately and is out of scope for this repo for now.
