# Progress log

## Day 1 — foundation (13 Dec 2026)

### What works

- **Docs:** README (architecture, stack, scaling, roadmap, honesty), `docs/architecture.md`,
  `docs/data-contracts.md`, ADRs 001–003.
- **Stack:** `docker compose` with Redpanda (+ console), TimescaleDB 2.17 / PG16, Redis 7.
  Topics `telemetry.v1` (12 partitions), `swaps.v1`, `charge_sessions.v1` are created and
  migrations applied by `make up`. Migrations are idempotent (re-run verified: all skipped).
- **Simulator:** 50k batteries / 18,518 drivers / 296 stations, numpy-vectorised.
  One 1-second tick at 50k takes ~16 ms (dry run: 300 sim-seconds in 4.8 s).
  Realtime and fast-forward modes; deterministic per seed (tested).
  One simulated May day at 50k (fast-forward, dry run, 84 s wall): 40,774 swaps,
  151 partial swaps, 0 stranded, 71,299 charge sessions.
- **Ageing truth:** calendar (√t, Arrhenius × SoC) + cycle (C-rate, deep-drain, temperature)
  booked to road / charger / shelf buckets, written to `data/truth/*.npz`, never the DB.
  For that May day the model's mean true wear per battery was road 0.0066 %, charger 0.0082 %,
  shelf 0.0134 % SoH. **These are outputs of our assumed parameters, not evidence**; they
  only show the model behaves sensibly (hot, full shelves dominate).
- **Ingest:** batched (5k msgs / 500 ms) consumers; COPY → staging → `INSERT … ON CONFLICT DO
  NOTHING`; Redis live hashes and per-station shelf sets; offsets committed after writes;
  invalid messages counted and skipped; metrics in Redis.
- **API:** `/health`, `/stats/ingest`, `/batteries/{id}`, `/stations/{id}/shelf` — all
  smoke-tested against live data (unknown battery → 404).
- **Tests:** 42 unit tests + 1 integration test, all passing (`uv run pytest -q`).
  Integration: 10,000 messages + 500 duplicates + 1 garbage message through a dedicated
  topic → exactly 10,000 rows, 1 counted invalid, Redis state correct, 2.6 s.
- **Honesty guard:** `tests/test_params.py` fails if any parameter lacks value/unit/source,
  or if anything is labelled field-measured.

### Load check — measured results (laptop: 12 CPUs, Docker 8 GB, Windows 11 + WSL2)

Run `20261213T134417Z`, 1 ingest process, sim and ingest on the host, stack in Docker.
Raw output: `data/loadcheck/<run>/results.json` and `batches_*.json` (not committed;
`data/` is git-ignored). Rate = messages committed in the steady window / time between the
first and last batch commits in it (window starts 30 s after the first batch).

**Acceptance run `20261213T142439Z` (`make loadcheck` defaults):**

| Phase | Offered | Ingested (steady) | Batch p50 / p95 / max | Time lag p95 / max | Offset lag max | Rows added |
|---|---|---|---|---|---|---|
| Sustained 50k, 30 s cadence, 10 min | 1,666.7 msg/s | **1,665.5 msg/s** | 219 / 281 / 437 ms | 0.78 / 1.03 s | 0 | 1,000,000 of 1,000,000 |
| Burst 3× (10 s cadence), 60 s | 5,000 msg/s | **5,004.4 msg/s** | 656 / 719 / 781 ms | 0.87 / 0.92 s | 0 | 300,000 of 300,000 |

**Extra run at 51k batteries (`20261213T141135Z`, sustained only), offered 1,700 msg/s:**
1,020,000 of 1,020,000 rows landed, offset lag max 0, time lag max 1.04 s, batch p95 282 ms.
The script at the time used the older window method (spawn time + 30 s → exit), which
included ~8 s before the sim sent anything and reported 1,683 msg/s. Recomputed from that
run's per-batch records with the corrected method (now in the script): **1,701.0 msg/s**.

Verdict against the targets:

- **Keep up with everything 50k batteries offer (1,667 msgs/s): MET.** 1,665.5/s ingested
  of 1,666.7/s offered, every message stored, offset lag 0. (Target reworded on Day 2: the
  original "≥ 1,700/s" was a rounding slip; measured numbers unchanged.) At 51k (1,700/s
  offered) it sustained 1,701/s, and the 3× burst sustained 5,004/s.
- **Lag < 5 s: MET** in every phase (max 1.04 s, including the 500 ms batching window).
- **3× burst: MET**, every message ingested, batches at the 5,000 cap.

Discarded runs: `20261213T135631Z_OVERLAPPED_INVALID` and `20261213T140101Z_OVERLAPPED_INVALID`
ran at the same time by mistake (a shell pipe hid a failed test and started a second load
check). They shared a consumer group and showed impossible numbers (more rows than
messages sent). They're kept only for the record. The first 50k run (`20261213T134417Z`,
old window method: 1,662 / 4,832 msg/s) finished before the overlap and agrees with the
acceptance run.

**Swap and charge-session ingest** (fast-forward, 5,000 batteries, 12 sim-hours, sent at
~10,600 msg/s): 3,488 of 3,488 swaps, 5,746 of 5,746 charge sessions and 720,000 of 720,000
telemetry rows stored; no errors.

### Bugs found and fixed today

- Swap/session IDs were `{seed}-{n}`, so two runs with the same seed collided and the second
  run's events would be dropped as duplicates. Now `{seed}-{run start epoch}-{n}`.
- Integration test race: it read the row count before the last batch committed (flaky,
  ~330 short). It now counts after the consumer stops (5/5 passes).
- A driver could swap every tick when a station had only low packs. Added a minimum SoC gain
  and a swap cooldown (params `drivers.min_soc_gain_pct`, `drivers.min_minutes_between_swaps`).

### Known issues / caveats

- The realtime load check ran at ~19:15–19:30 IST: almost no drivers were low on charge in
  that 10-minute slice, so it exercised telemetry (the 99.9 % stream), not swap/session
  volume. Swap/session ingest was checked separately with a fast-forward run (below).
- GNU make isn't installed on this machine; every Makefile command was run by hand.
  Install with `winget install ezwinports.make`, or use WSL.
- The app containers (`--profile app`, Dockerfile) were not built or tested today; ingest
  and API ran on the host via uv.
- Live values from Redis (`/batteries/{id}` → `live`) come back as strings.
- Ageing parameters cite Naumann et al. 2018/2020 as order-of-magnitude sources from memory;
  the exact fitted values must be checked against the papers before the pitch.
- Positions are a random walk; swaps are instant (no travel or queueing).
- PyPI downloads on this network stalled repeatedly; uv was installed from a manually
  downloaded wheel.

### Day 2 starting checklist

1. ~~Decide the load-check target wording~~ (done Day 2: keep up with 1,667/s at 50k).
2. Verify ageing parameters against the papers; update `source` strings with exact
   table/figure references.
3. `make up && make seed`, then fast-forward 7 days into the DB
   (`uv run python -m bg.sim.runner --mode fast-forward --days 7`); note the run time and
   row counts.
4. Ledger v0 (`src/bg/ledger/`): from telemetry + charge sessions + swaps only, estimate
   per-battery wear per interval and assign road / charger / shelf by state.
5. Attribution: road wear → the driver holding the pack (swap log), charger/shelf → station;
   split shelf heat into "avoidable" (above ambient + reference offset) vs environment.
6. Validation harness: compare ledger buckets with `data/truth/*.npz` per battery and per
   station (error metrics, rank correlation of stations).
7. Scores: shop = swaps × care-per-swap; driver gentle-km coins. Define both in params with
   sources/assumptions.
8. Ledger tables + migration 004; API stubs for ledger reads.

## Day 2 — damage ledger and scores (13 Dec 2026)

### Housekeeping

- Ingest target reworded: "keep up with everything 50k batteries offer (1,667 msgs/s) with
  lag < 5 s, plus ≥ 3× burst headroom". Day 1 measured numbers unchanged.
- **Ageing citations: NOT verified.** The TUM repository holding both Naumann papers blocks
  automated fetches (bot protection), so I could not read the fitted values. Every
  parameter citing Naumann is now `source: "UNVERIFIED — from memory: …"`, and a test
  fails if a paper citation is labelled anything else. **Please check these by hand**
  (Naumann 2018, J. Energy Storage 17:153–169, DOI 10.1016/j.est.2018.01.019; Naumann 2020,
  J. Power Sources 451:227666, DOI 10.1016/j.jpowsour.2019.227666):

  | parameter | value we use | what to check in the paper |
  |---|---|---|
  | `aging.calendar.k_ref_pct_per_sqrt_day` | 0.13 % SoH/√day at 25 °C, 100 % SoC | the fitted calendar k(T, SoC) and time exponent (we assume √t) |
  | `aging.calendar.t_ref_c` | 25 °C | the Arrhenius reference temperature |
  | `aging.calendar.ea_j_per_mol` | 50,000 J/mol | the fitted activation energy |
  | `aging.calendar.soc_factor_at_0` | 0.4 (linear to 1.0 at 100 %) | the SoC dependence (shape and values) |
  | `aging.cycle.k_pct_per_fec` | 0.005 % SoH/FEC | the cycle model: loss vs FEC (and exponent), at the paper's C-rate/DoD |
  | `aging.cycle.t_ref_c` | 25 °C | the cycle test temperature |

  The ledger's own estimator values (`ledger.estimator.*`) are deliberately offset from
  these. If the truth values change, the estimator offsets should be re-derived (ADR-004).
- Dockerfile and `--profile app` untouched (Day 4).

### What works

- **Simulator additions.** Day-to-day weather anomalies (σ 2.5 °C, correlated over ~3
  days, the same history for every seed). A vehicle odometer, now in telemetry as the
  optional `odometer_km` (contract v1, backward compatible; migration 004 adds the column).
  A planted-bad-actors scenario (`sim.yaml: bad_actors`, `--bad-actors`): 5 % of drivers
  swap at 3 % SoC with 1.5× load, and 5 % of shops run +10 °C hotter and plug returned packs
  in immediately. Normal shops rest a returned pack 10 min first (new assumption,
  `charging.baseline_rest_min`). Bad actors use their own RNG stream, so the rest of the
  world is identical (tested).
- **Ledger** (`src/bg/ledger`; design in `docs/architecture.md` §1.8, ADR-004).
  Independent estimator, counterfactual attribution with 6 reason codes, owners
  (driver / shop / policy / environment), ₹ and days of life.
- **Storage.** `wear_ledger` hypertable, `ledger_watermark` (per-partition), daily
  continuous aggregates per battery, station and driver (real-time aggregation on).
- **Worker** (`python -m bg.ledger.worker`). 12 battery-range partitions, 1-h windows,
  3-h lookback, idempotent delete+insert per window in the same transaction as the
  watermark update.
- **API.** `/ledger/batteries/{id}`, `/ledger/summary`, `/scores/drivers/{id}`,
  `/scores/stations/{id}`, `/stations/leaderboard?zone=`, `/rm/visit-list?zone=&n=`.
  Exercised by the integration test; not smoke-tested against a live uvicorn today.
- **Tests: 66 unit + 2 integration = 68, all passing** (`pytest -q`, 31 s). New: estimator
  monotonicity (heat, shelf SoC, depth, throughput, C-rate); per-interval wear
  conservation (20k random intervals); each reason lands only in its bucket; good
  behaviour → zero avoidable; owner mapping through the row explosion; time-aware holder
  lookup; peer-group fallback and normalisation; "more km never lowers coins"; shop care;
  windows sum exactly to one pass; window re-run identical; post-charge heat not booked to
  shops; a guard that the ledger code never references `bg.sim`, `aging_truth`,
  `load_factor`, `swap_threshold` or `shelf_temp_offset`; planted bad actors. Integration:
  400-pack sim (6 h, with bad actors) → TimescaleDB → worker → all six endpoints. It
  checks that the worker total matches the in-process engine (within float32 rounding),
  that re-running windows and the worker changes nothing, and the 404s.

### Ledger worker throughput — measured

50k batteries (seed 42), 2 sim-hours fast-forwarded through Kafka → ingest → TimescaleDB
(start pinned to 2026-12-12 with the new `--start`, to stay inside the retention window).
**1,195,000 of 1,195,000** telemetry rows landed; 417 swaps.
Worker, one process, 12 partitions × 2 windows: **12.45 s wall** for 1.195M new rows
(1.79M rows read including lookback) → **~96,000 new telemetry rows/s, ≈ 57× the
1,667 rows/s that 50k live batteries produce.** 198,152 ledger rows written.
Idempotency on this real data: re-running the 01:00 window on all 12 partitions, then
running the worker again, left count / Σ wear / Σ avoidable identical
(198,152 / 22.492902482 / 0.279672787).

### Proof run — planted bad actors, 20k batteries, 14 days (measured)

Run in-process: the simulator emits the same telemetry dicts it would send to Kafka, and
they go through the same `LedgerEngine` the worker uses. Kafka and the DB are skipped only
for speed (80.6M telemetry rows per run); the integration test shows the DB path gives the
same totals. Development seed **42**; reported seed **1042**, which was never looked at
before the code was frozen. No parameters were changed after seeing seed-42 results.
Two form changes were made *before* the dev run, on a 1-day 2k smoke run (seed 7), and
both are disclosed: (a) the calendar term switched to equivalent time (ADR-004);
(b) normal post-charge cool-down heat is no longer booked as shop heat.
Raw outputs: `docs/figures/results_seed1042.json` (report) and `results_seed42_dev.json`.

Run (seed 1042): 7,407 drivers, 119 stations, 80,640,000 telemetry rows, 244,591 swaps,
256,807 charge sessions, 0 stranded, 0 gaps skipped; 643 s wall, of which ledger 235 s
(**~343,000 rows/s in-process**).

**1. Accuracy vs `aging_truth` (per battery, wear accrued over the 14 days):**

| | seed 1042 (report) | seed 42 (dev) |
|---|---|---|
| Pearson r | **0.978** | 0.977 |
| R² (linear fit = r²) | **0.957** | 0.955 |
| R² vs y = x (no refit) | **0.918** | 0.917 |
| Spearman (ranking) | 0.998 | 0.998 |
| Σ estimate / Σ truth | **0.935** | 0.936 |
| road / charger / shelf, est÷truth | 1.04 / 1.00 / 0.83 | 1.04 / 1.00 / 0.83 |
| road / charger / shelf, r | 0.983 / 0.987 / 0.974 | 0.983 / 0.987 / 0.973 |

Figure: `docs/figures/calibration.png`. The ledger reads ~7 % low overall. Shelf wear is
17 % low, and the fastest-wearing packs (the youngest, where `1/√age` is large) are
overestimated by up to ~50 %.

**2. Detection (seed 1042):**

| | result |
|---|---|
| Drivers, worst k = 370 (= planted) by peer-normalised score | **precision = recall = 0.965** (357/370) |
| Drivers, same k, raw score (no referee) | precision = recall = 0.919 (340/370) |
| Drivers, worst 2k, normalised | recall 1.000 |
| Shops, worst k = 6 (= planted) | **precision = recall = 1.00** (6/6) (dev seed: 5/6) |
| Planted shops in the RM visit list (top 4 per zone × 5 zones = 20) | **6 of 6** (dev: 6 of 6) |
| Planted shops in the global top 20 by shop-caused ₹/swap | 6 of 6 |

Planted shops cost 38–72 ₹ of shop-caused avoidable wear per swap, against ≤ 16 ₹ for any
other shop (`docs/figures/detection.png`). Their top reason is HOT_SHELF (76–82 %), for
example "HOT_SHELF: 82% of avoidable wear — packs wait on a shelf hotter than the outside
air (shop heat)". HOT_CHARGE is a small share even at planted shops; see known issues.

**3. Fairness (seed 1042).** Flagged = in the worst 370.

| group (not planted) | n | FPR with referee | FPR without |
|---|---|---|---|
| well-behaved (threshold ≥ 20 %, load ≤ 1.1), all | 2,596 | **0.000** | 0.000 |
| well-behaved, hottest tercile of driving ambient | 859 | 0.000 | 0.000 |
| well-behaved, oldest-pack tercile (lowest SoH) | 886 | 0.000 | 0.000 |
| all not-planted drivers | 7,037 | **0.0018** (13) | 0.0043 (30) |
| … e-rickshaw | 4,205 | 0.0029 (12) | 0.0071 (30) |
| … delivery 2W | 2,832 | 0.0004 (1) | 0.000 (0) |
| … hottest tercile | 2,346 | 0.0013 (3) | 0.0021 (5) |
| … oldest-pack tercile | 2,346 | 0.0021 (5) | 0.0030 (7) |

Plain reading: genuinely good drivers are never flagged, with or without the referee,
because good driving produces ~zero avoidable wear in any conditions. The referee matters
for borderline drivers. Without it, 30 non-planted drivers are flagged, all e-rickshaws
(their packs work harder per km); with it, 13. It also lifts precision from 0.919 to
0.965. **Not shown: a pack-age effect.** Capacity fade isn't modelled in the simulator's
SoC dynamics, and the fleet spans only ~94–100 % SoH, so "older pack" barely changes wear
per km here. The SoH band is in the peer key, but this run can't prove it matters. The
"hot week" confounder is also weak: the two weeks averaged 34.1 °C and 35.7 °C while
driving.

**4. Wear split, baseline policy (seed 1042, 20k packs, 14 days):**

| | road | charger | shelf |
|---|---|---|---|
| ledger | 27.5 % | 31.4 % | **41.1 %** |
| truth | 24.6 % | 29.2 % | 46.2 % |

| owner | share of all wear | ₹ (20k packs, 14 d) | days of life per pack |
|---|---|---|---|
| environment / usage (unavoidable) | 71.1 % | 90.7 lakh | 9.95 |
| **shop** (HOT_SHELF 14.8 %, HOT_CHARGE 1.3 %) | **16.1 %** | 20.5 lakh | 2.25 |
| **policy** (FULL_DWELL 11.9 %, FAST_CHARGE 0.0 %) | **11.9 %** | 15.1 lakh | 1.66 |
| driver (OVERLOAD 0.7 %, DEEP_DISCHARGE 0.3 %) | 1.0 % | 1.3 lakh | 0.14 |

Avoidable = 28.9 % of all wear. Fleet average fade: 0.0203 SoH points per pack per day.
₹ = fade / 20 points × ₹45,000 (pack cost is an `approx` placeholder). Figure:
`docs/figures/wear_split.png`. The policy bucket (FULL_DWELL) is what the Day 3 scheduler
targets. About 30 % of the shop bucket comes from the 6 planted shops.

**Coins vs wear saved (seed 1042): the coins do NOT pay for themselves at the current
rate.** Coins cost ₹2.04 per driver-day (₹2.11 lakh over the run; planted bad drivers
earn ₹1.59/day, others ₹2.06). Total driver-caused avoidable wear in the whole fleet is
only ₹1.26 lakh, and the wear saved by better-than-median drivers relative to their peer
median is ₹6,326. Drivers own only 1 % of wear in this world. Even perfect behaviour
couldn't fund 0.02 coins/km. See the fix below.

### Known issues / caveats

- **The ledger is only as right as the model gap allows.** The ~7 % overall low reading is
  dominated by shelf wear (−17 %). Young packs are overestimated: the stateless
  equivalent-time form approximates past fade as `k_hist √age`, which is too small for
  packs only days old. Fix: carry a per-pack fade state seeded from BMS SoH (needs state
  in the worker, Day 3+).
- **Shop care score as specified is harsh.** `care = 1 − x / zone median` gives the
  median shop 0, and **49.6 % of shops score exactly 0** (median care 0.009). Every shop
  at or worse than its zone median gets no bonus. If that isn't intended, use e.g.
  `1 − x / (2 × median)`, so the median shop gets 0.5. I did not change it.
- **The driver "ratio to peer median" is large for normal drivers** (often 10–40×),
  because most drivers' avoidable wear is near zero, so the median is tiny. The ranking is
  fine; the number reads oddly. For display, a percentile within the peer group would be
  clearer.
- **HOT_CHARGE barely separates planted shops.** Road driving heats packs by only ~2 °C, so
  "plugging in hot" doesn't create much heat in this simulator. Planted shops are caught
  through HOT_SHELF (their +10 °C shop). A real "hot from the road" signal needs field
  temperature data.
- **The hot-week / older-pack confounders are weak in this world** (see Fairness), so the
  referee's value is shown mainly against the segment confounder.
- The proof run bypasses Kafka/DB for speed (80M rows). The DB path is covered by the
  integration test and the 50k worker measurement, not by a 14-day DB run.
- Drivers holding a pack before their first swap have no driver id in the worker (the
  harness gets rental records at t = 0; the DB has no rental table). The holder lookup is
  two-deep, so a pack handed out twice within one interval can be misattributed (rare).
- Ambient temperature for the ledger comes from `bg.common.weather`. It is the same
  "public weather feed" the simulator uses, so the ledger knows the weather perfectly
  (real weather data is good but not perfect).
- The seed script still writes `drivers.load_factor`, `drivers.swap_threshold_soc` and
  `stations.shelf_temp_offset_c` (simulator internals) to the DB. A test guards that the
  ledger never reads them; ideally they shouldn't be in the operational DB at all.
- Figures are drawn with C:\Python39's matplotlib, with a `six.py` copied from pip's
  vendor folder onto PYTHONPATH (PyPI still times out; the venv has no matplotlib). uv
  wasn't on PATH today; everything ran with `.venv/Scripts/python.exe`.
- `make` is still not installed; commands were run by hand.

### Day 3 checklist

1. **Check the UNVERIFIED Naumann values by hand** (table above); update sources to
   `lab paper:` with table/equation numbers, and re-derive the estimator offsets.
2. Decide the shop-care formula (keep `1 − x/median`, or `1 − x/(2·median)`) and the coin
   rate. At 0.02 coins/km, coins cost ~1.7× all driver-caused wear. Either cut the rate
   below ~₹0.5/driver-day, or fund coins from the shop/policy savings and say so.
3. Forecast: packs needed per station per hour, from swap history plus live SoC/location.
4. Scheduler (same `ChargingPolicy` interface): cool-down lock, just-in-time charging to
   shrink FULL_DWELL (11.9 % of all wear today), safety buffer. Compare against baseline
   on the same seeds; report stranded/partial swaps alongside wear saved.
5. Re-run the ledger split under the scheduler: the policy bucket should shrink while the
   drivers' and shops' buckets stay put (same seeds).
6. Optional: per-pack fade state from BMS SoH, to fix young-pack overestimation.
7. Optional: keep simulator-internal columns out of the operational DB.
