# Progress log

> **Latest: Session 10 (2026-12-20), development only.** New standing rule: Guardian is
> never worse than baseline on service. Level 4 fails it at N_min (3 fixes failed); **level 3
> passes: 34.8 % wear cut, net INR 0.70 M per month mid** (8,000 packs, seeds 43-52). At
> 1.25x N_min no level passes; at 1.5x level 2 passes (45.7 %, fragile). No blind test yet.
> Report: `docs/reports/SESSION10_REPORT.md`.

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

## Day 3 (addendum) — verified ageing model, opening hours, overnight scheduler (14 Dec 2026)

### What changed

- **Ageing truth = Schimpe et al. 2018** (JES 165 A181), the full model: Eq. 23 integrated
  in the rate-based form of Eq. 24, Ua(SOC) from Eqs. A1–A2. **Verified against the paper
  myself**:
  - every Table IV value matches the addendum, including the text values 3.694e-4,
    20592, 1.456e-4, 32699, 4.009e-4, 55546 and 2.031e-6;
  - the sign flips in Eq. 16/18 and 21 are as stated;
  - x_a end points from Table AI;
  - my Eq. A1 reproduces Ua(50 %) = 0.1233 V against the paper's 0.123 V.

  The Naumann citations are gone; a test requires every `aging.*` source to cite Schimpe.
  The PDF first in `docs/papers/` was corrupted (1.29M bytes replaced by U+FFFD). I
  verified against the publisher's copy, and your second copy is byte-identical to it.
  **The PDF is not committed:** it carries a download stamp with an IP address.
- **One interpretation to note:** in Eq. 9 the text layout leaves it ambiguous whether +k0
  sits inside the second exponential. I put it outside, as an additive offset. Inside,
  exp(k0) would be a constant factor indistinguishable from k_Cal,Ref.
- **Cell → pack (ADR 005):** `pack.cells_parallel` 17, `pack.cells_series` 16
  (assumptions). Pack current and Ah ÷ 17 before the model; C-rate relative to 3 Ah.
- **Depth of discharge is off:** `ledger.estimator.cyc_dod_enabled: false`, so
  DEEP_DISCHARGE is always 0. Drivers are blamed only for OVERLOAD (extra Ah and heat
  per km).
- **Estimator re-derived** against the new truth, still 15–25 % off (ADR 004 update).
  Two form changes, both disclosed, made on the 2k-pack smoke seed 7 before seeds 42/1042
  were run:
  - calendar is now the paper's real-time `k·dt/(2√age)`. The old equivalent-time form
    read 1.34× high against this truth;
  - cycle wear gets a `√(365 d/age)` factor.
- **Opening hours** 08:00–22:00 (`source: driver reviews on Play Store — verify in app`).
  Closed means no swaps. Baseline staff plug packs in only while open, and a session that
  is running at closing finishes unattended.
- **Scheduler** (`policies/scheduler.py`, `--policy scheduler` in `proof_run.py`). Same
  hand-out rule as the baseline:
  - while open, it charges only for yesterday's swaps in the next 4 h (+50 %, at least
    2 packs);
  - at closing it takes packs off chargers;
  - overnight it charges what the morning needs, planned backwards from opening so
    packs reach full ~30 min before 08:00.
- `docs/savings.md` (stress ratios and results), `docs/pitch_quotes.md` (Outlook
  sentence, p. A192), README chemistry caveat.
- **Integration tests made time-of-day independent.** Two failures today were test bugs:
  - the reference sum included reports stamped exactly at the worker's half-open window
    end (a 0.203 % miss against a 0.2 % tolerance; after the fix they agree);
  - the window was "now − 8 h", which can fall before opening. It is now pinned to
    07:30–13:30 IST yesterday.

  Cleanup DELETEs lift `timescaledb.max_tuples_decompressed_per_dml_transaction` for
  their own session: older chunks are compressed by now.
- **Tests: 73 unit + 2 integration = 75, all passing** (`pytest -q`, 31 s); ruff clean.
  New tests:
  - the paper's reference points (Ua(50 %), k at 50 %, 45/25 °C ratio, cold-term signs,
    82 % step);
  - Eq. 24 integration equals the closed form at constant conditions;
  - pack scaling;
  - DoD off by default, and on behind its flag;
  - closed stations: no swaps and no staff plugging;
  - the overnight scheduler: fewer full-hours, at least as many ready packs at opening;
  - the scheduler's demand hold-back.

### Model numbers (Schimpe Eq. 9, A1–A2; `docs/savings.md`)

- kCal(100 %) / kCal(SoC): **3.31× at 20 %, 2.73× at 25 %, 2.28× at 30 %**, the same at
  25 °C and 40 °C (the T and SoC factors multiply).
- kCal(45 °C) / kCal(25 °C) = **1.69×** at equal SoC (1.31× at 35 °C). Not "doubles every
  10 °C".

### Proof runs (20k packs, 14 days, planted bad actors) — measured

Seed 1042 = report, seed 42 = dev. Each run: 80,640,000 telemetry rows, 0 gaps, about
12.5 min wall. The ledger runs at ~320k rows/s in-process.

**Ledger accuracy vs the new truth (baseline policy):**

| | seed 1042 | seed 42 |
|---|---|---|
| Pearson r | **0.9996** | 0.9997 |
| R² linear | 0.9992 | 0.9993 |
| R² vs y = x | **0.981** | 0.981 |
| Spearman | 0.9993 | 0.9994 |
| Σ est / Σ truth | **0.924** | 0.923 |
| road / charger / shelf est÷truth | 0.96 / 1.02 / 0.88 | 0.96 / 1.02 / 0.87 |

Under the scheduler: r 0.9994, est/truth 0.959 (seed 1042). The ledger reads ~8 % low,
mostly the shelf (−12 %). That follows from the deliberate offsets, not tuning.
`docs/figures/calibration.png`.

**Wear split, baseline (seed 1042):**

| | road | charger | shelf |
|---|---|---|---|
| ledger | 30.0 % | 17.3 % | **52.8 %** |
| truth | 28.7 % | 15.7 % | 55.6 % |

| owner | share | ₹ (20k packs, 14 d) | days of life / pack |
|---|---|---|---|
| environment / usage | 70.4 % | 60.2 lakh | 9.85 |
| **policy** (FULL_DWELL 22.9 %) | **22.9 %** | 19.6 lakh | 3.21 |
| shop (HOT_SHELF 6.1 %, HOT_CHARGE 0.2 %) | 6.3 % | 5.4 lakh | 0.89 |
| driver (OVERLOAD 0.38 %, DEEP 0) | **0.38 %** | 0.33 lakh | 0.05 |

Avoidable: 29.6 % of all wear. Fleet fade: 0.0136 SoH points per pack per day. Compared
with Day 2, the driver share shrank from 1.0 % to 0.38 % (as expected, with DoD gone),
and the policy share grew from 11.9 % to 22.9 %, because SoC on the shelf matters more
in this model.

**Detection (seed 1042, baseline):**

| | result | Day 2 |
|---|---|---|
| drivers, worst 370, peer-normalised | **0.919** precision = recall (340/370) | 0.965 |
| drivers, same, raw | 0.741 (274/370) | 0.919 |
| drivers, worst 2k, normalised | recall 1.000 | 1.000 |
| shops, worst 6 | **6/6** | 6/6 |
| planted shops in the RM list (20) / global top 20 | 6/6 / 6/6 | 6/6 / 6/6 |

Dev seed 42: drivers 0.951 normalised vs 0.768 raw; shops 5/6, RM list 5/6 (scheduler
run: 6/6). Bad drivers can now be caught only through overload, so precision fell. The
referee is now worth much more: +18 points vs +5 on Day 2.

**Fairness (seed 1042):**
- Well-behaved drivers (n 2,596) are flagged **0** times with or without the referee, in
  every subgroup.
- Not-planted drivers flagged: **30 (0.43 %) with the referee vs 96 (1.36 %) without**.
  - e-rickshaw: 23 vs 93;
  - delivery 2W: 7 vs 3;
  - hottest tercile: 11 vs 20;
  - oldest-pack tercile: 6 vs 13.

**Coins:** ₹2.14 lakh of coins against ₹0.33 lakh of driver-caused wear: 6.6× (Day 2: 1.7×).
At 0.02 coins/km they cannot be funded by driver behaviour in this model.

**Opening hours and scheduler (truth, seed 1042; seed 42 in brackets):**

| | baseline | scheduler |
|---|---|---|
| all wear | 4,112 | 3,202 (**−22.1 %**; dev −22.0 %) |
| shelf wear | 2,286 | 1,429 (−37.5 %) |
| overnight shelf wear | 952 = **41.7 % of shelf** (41.8 %) | 467 (**−50.9 %**; dev −50.9 %) |
| overnight at ≥ 98 % SoC | 937 (98 % of overnight shelf) | 292 (**−68.9 %**; dev −68.9 %) |
| partial swaps | 4,899 (2,804) | 2,901 (1,078) |
| stranded | 0 | 0 |
| drivers at 0 % SoC at the end | 35 | 36 |

The ledger agrees on the overnight shelf share without seeing the truth: 40.4 %
(scheduler 32.1 %; truth 41.7 % / 32.7 %).

### Known issues / not verified

- **Opening hours are from Play Store reviews**, not the app. Every station is assumed to
  keep the same hours.
- The scheduler's forecast is "same hours yesterday", per station. Day 1 of a run has
  no history, so it behaves like the baseline. There is no live SoC/location forecast
  yet.
- At night, drivers whose shift runs past 22:00 or starts before 08:00 just wait, and
  can hit 0 % (35 drivers at the end of the baseline run). Battery Smart's real night
  service is unknown.
- **Chemistry is assumed LFP.** If Battery Smart packs are NMC, the ageing model must be
  re-parameterised. Cell format and the 17P16S layout are assumptions (ADR 005). Cell
  spread and thermal gradients are not modelled, so pack fade is probably understated.
- The Eq. 9 k0 placement is my reading of an ambiguous layout. I give the reason above.
- The prior wear (start SoH) leaves out the high-SoC low-temperature term (~0 above
  25 °C).
- The estimator has no low-temperature terms: winter mornings will be under-read.
- The shop care formula still gives the median shop 0 (50 % of shops); not changed.
- Coins at 0.02/km are 6.6× all driver-caused wear: a decision for you.
- Driver precision fell to 0.92 because DoD is no longer blamed. That is the correct
  consequence of the paper, not a regression.

### Day 3 checklist (remaining)

1. Live demand forecast (packs per station per hour from swap history + live SoC/location)
   to replace "yesterday".
2. Decide the coin rate and shop-care formula.
3. Confirm opening hours in the app; per-station hours if they differ.
4. Confirm pack chemistry and cell layout with Battery Smart, or flag them in the pitch.

## Day 3 finish — work log (14 Dec 2026)

### Finding: night demand outruns the night network (not a feature yet)
With every station closing at 22:00 (`stations.share_24h = 0`), **~3,100 driver shifts end
early in 7 days because no station is open** (5k packs, report seed 1042: 3,095 under
both policies; dev seed 42: 3,222). These are drivers whose shift runs past closing and
whose pack runs down at night. With 10 % of stations open 24 h, the count drops to 0, but
the demand moves: the one 24-hour station in the 5k world gets ~110 swaps between 06:30
and 08:30, more than its whole stock (83 packs), and strands drivers under *both*
policies. Night demand needs more 24-hour capacity, not a smarter charger plan.

### Scheduler stranded more drivers than the baseline: diagnosed and fixed
Speed-check setup (5k × 7 d, seed 1042, 10 % 24 h): scheduler 46 stranded vs baseline 15.
- **Where:** all at the 24-hour station, 07:00–08:00 local, both policies.
- **Why:** not the forecast's size (it predicted 130–141 packs), but timing against
  charger capacity. It started charging when the rush entered its 4 h window (03:30);
  83 packs on 29 chargers need ~6 h, so it entered the rush with 39–47 full packs vs the
  baseline's 74–83. A second station (#21) was charger-bound in the afternoon the same
  way, causing partial swaps; those left drivers lower at night, adding rush demand.
- **Also:** policy comparisons drifted because the swap-station choice shared the random
  stream with driving noise. It now has its own stream (common random numbers): with no
  24 h stations both policies now give identical swap and blocked counts.
- **Fix (hard constraints, ADR-006 update):** one deadline plan per station over a 12 h
  hourly P90 profile (closed neighbours' demand is in it), backward-filled on the real
  chargers; packs due now start now (spare buffer is a floor); charging packs count only
  from their ETA; a station that is stock- or charger-bound in the lookahead charges every
  pack at once, like the baseline.
- **Acceptance (5k × 7 d, 30 s ticks), baseline → scheduler:**

| seed | 24 h share | stranded | blocked by closure | partial swaps | wear reduction | overnight full-dwell cut |
|---|---|---|---|---|---|---|
| 1042 | 10 % | 13 → 4 | 0 → 0 | 336 → 336 | 26.4 % | 64.6 % |
| 1042 | 0 % | 0 → 0 | 3,095 → 3,095 | 3 → 3 | 31.4 % | 68.8 % |
| 42 | 10 % | 0 → 0 | 0 → 0 | 90 → 94 | 26.5 % | 65.4 % |
| 42 | 0 % | 0 → 0 | 3,222 → 3,222 | 9 → 9 | 32.1 % | 70.7 % |

  Before the fix the reduction read 23.7 % (seed 1042, 10 %) with 3× the stranding; the
  fixed numbers are not comparable to Day 3's −22.1 % (different hours model, forecast).

### Speed check: 5-minute ticks rejected
5k × 7 d, seed 1042: the wear reduction moved +1.01 pp and stranding halved (15 → 7,
46 → 21) at 5-min ticks. Stranding depends on tick size, so headline runs stay at 30 s.

### Profile (2k × 2 d, scheduler + ledger, 26 s under cProfile)
Top 3: ledger re-parsing telemetry dicts (26 %), simulator building them (22 %), ledger
maths (18 %; the ageing truth is ~10 % of the run). numba alone: ≤ ~1.15×. Passing arrays
straight to the ledger: ~1.5–1.8× (est.). Not built (decision: not now).

### Known gap
`/stations/{id}/plan` (`bg/forecast/plan.py`) still applies the earlier need-based rules
(P90 of the next hours + spare; backward fill to opening), not the scheduler's deadline,
scarcity and charger-saturation rules. Align before the plan is shown to anyone.

### Headline runs (20k × 14 d, 30 s ticks, report seed 1042, 10 % 24 h) — measured

| | May base | May auto | May adv 60 % | Dec base | Dec auto | Dec adv 60 % |
|---|---|---|---|---|---|---|
| wear cut (truth) | | **30.2 %** | **27.0 %** | | **29.4 %** | **26.4 %** |
| overnight full-dwell cut | | 71.6 % | 62.6 % | | 71.8 % | 62.8 % |
| stranded | 513 | 425 | 442 | 513 | 425 | 442 |
| blocked by closure | 0 | 0 | 0 | 0 | 0 | 0 |
| partial swaps | 7,781 | 6,682 | 6,880 | 7,781 | 6,682 | 6,880 |
| ledger accuracy (per-pack r) | 0.9996 | 0.9966 | 0.9971 | 0.9996 | 0.9968 | 0.9973 |

Forecast (1 h, per station): P50 MAE 2.04–2.06 vs naive 2.46–2.47 (−16 to −17 %); P90
coverage 0.885–0.887. 4 h: MAE −14 to −15 % vs naive, coverage 0.90–0.91; no better than
habit alone at 4 h. Season changes wear only; swap/stranded counts are identical across
May and December. The baseline strands 513 drivers at this scale: a stock problem,
not caused by the scheduler. Details, sensitivity table and savings calculator
(₹21–54 crore/yr, assumptions labelled) are in `docs/savings.md` §4 and §6.

**Bug found in the sweep:** `--set` cast overrides to the YAML type, and
`scheduler.forecast_noise_frac` was the int `0`, so ±30/50 % noise ran as 0. Fixed in `6c0ebc9`
(day4: fractional values of int params are kept). The two noise sweeps were rerun; ±50 % ran
after the day4 merge, whose scheduler reproduces the pre-merge reference sweep exactly
(truth 374.803, stranded 4, partial 336).

### Day 3 status
Done: per-station hours + blocked-by-closure; partial swaps defined; live forecast
(P50/P90, `driver_intent`); scheduler with stranding as a hard constraint; advisory mode
and compliance sweep; May + December; sensitivity table + PNG; savings calculator;
`/forecast/stations/{id}`, `/stations/{id}/plan`, `/experiments/latest`; shop care with a
frozen reference; ADR-006.
Not done: no experiment published from these runs yet; no field data anywhere. The
known gap above is closed by the day4 merge (`/stations/{id}/plan` now calls
`bg.scheduler.core.plan_station`, the simulator's planner).

### Decisions needed
1. The ₹20,000 pack cost in the calculator vs the ledger's ₹45,000 placeholder: which one?
2. The 10 % share of 24 h stations: confirm with Battery Smart or keep it as an assumption.
3. Baseline stranding of 513 drivers in 14 days at 20k packs: report it as a stock finding?

## Day 4 — one planner, loyalty, /v1 API, capacity advisor, Docker demo (14 Dec 2026)

All work was done on branch `day4` in a separate worktree while the Day 3 chain ran, then
merged at `517a3d9`. Measurement runs: 5k packs × 7 d, seed 1042, 30 s ticks, no ledger
(truth + counters). Wear reduction is always against the baseline policy in the same
configuration. Raw output: `data/proof/seed1042_d4_*/meta.json` (not committed).

### 1. One planner for the simulator and the API
- `bg.scheduler.core.plan_station` is the only planner. The simulator policy, the API
  (`/stations/{id}/plan`, the shop view) and the scheduler worker all call it.
  `test_api_plan_equals_sim_plan` checks that a real simulated world and the API path
  produce the same plan. Before vs after the refactor (2k × 2 d): identical swaps,
  sessions, partial swaps and truth wear.
- Integration tests re-run: 2 passed (v1 checks included).
- **Fallback frequency** (5k × 7 d, scheduler):
  - 486 of 4,500 planned station-hours fell back to "charge everything" (10.8 %).
  - 340 of those (70 %) were triggered at slot 0, the current hour.
  - By local hour, fallbacks are almost all 08:00–18:00, peaking at 42 at 09:00.
  - By station, they are concentrated: STN0008 112, STN0021 62, STN0025 48, STN0017 37.
  - The slot-0 share is a planner-granularity effect. A pack that will be full within the
    current hour is not counted as supply, so a one-pack shortfall in the current hour
    triggers a full fallback. Not changed today, because it would change the measured
    results. Listed as a decision.

### 2. Loyalty (`src/bg/loyalty/`) — measured, and weak as a forecast lever
The scheduler runs with 70 % of intents honoured. Coins per driver-day are averaged over
all drivers.

| intent adoption | off-peak share | wear red. | forecast MAE | P90 coverage | stranded | partial | coins / driver-day | intents kept |
|---|---|---|---|---|---|---|---|---|
| 0 | 0 | 26.4 % | 1.41 | 0.915 | 4 | 336 | – | – |
| 0 | 10 % | 26.8 % | 1.38 | 0.917 | 5 | 305 | 0.95 | – |
| 0 | 20 % | 26.9 % | 1.38 | 0.913 | 3 | 289 | 0.98 | – |
| 10 % | 0 | 26.2 % | 1.43 | 0.927 | 6 | 355 | 1.73 | 62 % |
| 10 % | 20 % | 27.1 % | 1.45 | 0.925 | 1 | 320 | 1.76 | 62 % |
| 30 % | 0 | 25.9 % | 1.55 | 0.946 | 7 | 400 | 3.28 | 62 % |
| 30 % | 20 % | 26.3 % | 1.60 | 0.940 | 1 | 303 | 3.30 | 61 % |
| 60 % | 0 | 25.6 % | 1.87 | 0.958 | 3 | 396 | 5.55 | 62 % |
| 60 % | 20 % | 25.6 % | 1.80 | 0.961 | 1 | 372 | 5.52 | 62 % |

Every run had 0 swaps blocked by closures. The full 12-run grid is in the batch output.

- **Intents make the P50 forecast worse, not better.** MAE goes from 1.41 to 1.87 at 60 %
  adoption. P90 coverage improves (0.915 → 0.958), but only because the P90 gets wider.
  The habit forecast already predicts these drivers well. The intents add weight to swaps
  that are already expected, and 30–40 % of them don't happen at the stated station and
  time.
- Intents kept: 61–62 %, below the 70 % honour rate, because some honoured trips still
  miss the ±20-minute window.
- Wear: intents cost 0.2–0.8 pp of wear reduction. Off-peak shifting adds 0.4–0.9 pp and
  cuts partial swaps (336 → 289 at 20 %). Neither moves wear much.
- Coins: 1–5.5 per driver-day, against a daily cap of 15.

### 2b. Partial-pack offer (opt-in, 10 % 24 h config)
- With the offer switched on:
  - 380 offers, 60 accepted.
  - 273 drivers waited for a full pack (mean wait 18.5 min). 47 took the best pack anyway.
- Stranded 4 → 0. Wear reduction 26.4 → 26.8 %.
- Partial swaps 336 → 379, because accepted offers count as partial swaps.
- 0 packs were blocked by the calibration rule (max 1 cycle since full; K = 10). It never
  triggers in 7 days.
- Pricing is pro-rata by energy, marked `source: assumption`.

### 2c. Staging: rejected (ADR-007)
- 10 % 24 h config: staging to 50 % cuts wear reduction from 26.4 to 13.0 %; stranded 4 → 1.
- No 24 h stations: wear reduction 31.4 → 15.5 %; stranded 0 → 0.
- The rule was "fewer stranded and ≤ 1 pp less wear reduction", so parking at the
  returned SoC stays.

### Forecast-noise sensitivity (re-run after the `--set` fix)
Wear reduction with forecast noise of 0 / ±30 % / ±50 %: 26.4 / 25.6 / 25.1 %. Fallback
hours: 10.8 / 13.6 / 15.2 %.

The Day 3 `sw_noise*` runs are invalid. `--set` cast 0.3 to int 0, so they ran without noise.

### 3. `/v1` API
- Role keys (`X-API-Key`: shop / driver / company), pagination envelope, OpenAPI with
  41 paths.
- Shop, driver and company views as specified.
- Code review fixes:
  - Intents settle only on swaps inside the ±20-minute window, and the intent is claimed
    before coins are credited.
  - Redeem idempotency keys are per driver.
  - Live stats, clock and sources now need a key.
  - Driver keys cannot open the station-level WebSocket.
- Not fixed (decision): keys are per role, not per identity. Any driver key can act as any
  driver.

### 4. Capacity advisor (`scripts/capacity_advisor.py`): runs, but its advice is weak
- Station #21 (STN0021, 5k world): **"+28 chargers"** (24 → 52).
- The station had 0 partial and 0 stranded swaps in 7 days. The advice is driven entirely
  by its 62 fallback hours, because the pass rule demands ≤ 1 fallback hour.
- Similar advice elsewhere: +18 chargers at STN0002, +27 at STN0007.
- For two stations it says "capacity does not fix it".
- This is planner-churn advice, not service advice. Proposed fix: judge on partial and
  stranded swaps only, and report fallback hours as information. Listed as a decision.

### 5. Docker demo
- `docker compose -p bg-demo --profile app up -d --build --wait` (`make demo`).
- Cold start from `down -v`: **155 s** until all services are healthy (layers cached; the
  26 h history takes 123 s). Ingest then needs about 4 more minutes to drain 2.7M history
  messages.
- Bug found and fixed: `World` without an explicit seed crashed. This broke `make seed`,
  the seed container and the live sim.

### 6. Live numbers inside Docker (12 cores, Docker VM 8 GB)
- **50k realtime, 10 min** (Day 1 host numbers in brackets):
  - Ingest median 1,702 msg/s for 1,667 offered (1,665.5).
  - Offset lag median 0.
  - Batch p95 median 1,634 ms (281 ms). About 6× worse: TimescaleDB, ingest and the
    scheduler each reach ~175–185 % CPU in one VM.
  - Scheduler: 740 plans/min.
  - Ledger lag median 3,680 s. The ledger closes hourly windows, so up to about an hour
    of lag is by design.
- **WebSocket, 3 viewers for 60 s** (city / district SZ09 / station STN0012):

  | viewer | frame size | build p50 / p95 | latency p50 / p95 |
  |---|---|---|---|
  | city | 32 KB | 222 / 684 ms | 1.5 / 2.2 ms |
  | district | **515 KB** (5,000 of 5,069 points, sampled) | 166 / 648 ms | 17 / 22 ms |
  | station | 26.5 KB | 342 / 1,636 ms | 1.0 / 1.3 ms |

  - The station level was 9.3 s p50 before caching the forecast and care table.
  - API CPU: median ~30 %, max 66 %.
- **Foreign feed** (`fleetx`, own field names and units):
  - Live state 5.0 s, live map 5.1 s, DB telemetry 7.2 s after switch-on.
  - **Wear ledger: not within 60 s.** Hourly windows; the "ledger within 10 s"
    requirement is not met.
- **6a: 270k packs at a 30 s cadence:**
  - The simulator offered 8,934 msg/s at full speed.
  - One ingest worker managed ~6,600 msg/s. Offset lag grew without levelling off to
    1.27M in 6 minutes. Batch p95 2.25 s.
  - Peak memory: TimescaleDB 2.4 GB, Redpanda 1.0 GB, about 4.4 GB in total.
  - Retry with 3 ingest replicas (12 partitions), starting with that 1.4M backlog:
    - First 4 minutes: ingest ran 12.5–13.6k msg/s and drained the backlog to ~0.40M.
    - Last 2 minutes: throughput fell to 9.1–10.9k msg/s and the lag levelled off at
      360–430k. The backlog was not cleared.
    - The simulator itself slipped to 0.9× real time. Batch p95 2.6 s.
    - Peak memory: TimescaleDB 2.1 GB, Redpanda 1.0 GB, about 200 MB per ingest worker.
    - Verdict: 270k needs ≥ 3 ingest workers, and even then this laptop has no headroom.
      TimescaleDB, the simulator and the scheduler all compete for the same 12 cores.
- `make demo-replay STATION= PROFILE=`: replays one station from a field profile
  (`profiles/field_template.yaml`; every field is `source: field-measured | assumption`).
  - On the all-assumption template: shelf wear 15 % lower with the scheduler; 0 partial,
    0 stranded in both.
- Districts are "simulation zones" (4 × 3 grid). No real boundary file was downloaded;
  see `docs/data-sources.md`. `config/stations.yaml` takes manual coordinates and ships
  empty.

### Day 4 status
Done: sections 1–4. Section 5 Docker cold start. Section 6: live, WebSocket, clock,
sources, foreign feed, replay and the scale test.

Not done / not met:
- Ledger within 10 s for foreign packs.
- 270k without a backlog. One worker fails; three keep pace but don't clear the backlog.
- A real district GeoJSON.
- The demo's live sim starts a fresh world at "now" instead of continuing the seeded history.
- New Python dependencies (websockets, psutil, pyarrow) are in `uv.lock` and the images,
  but not in the host venv.

### Decisions needed (Day 4)
1. Slot-0 fallback: count packs finishing within the hour as supply? This would change
   the headline numbers, so it needs a re-run.
2. Capacity advisor: judge on service only (partial + stranded), with fallback hours as
   information?
3. Intents hurt the P50 forecast. Keep them as a loyalty feature only, or weight them
   lower (or only for drivers with a track record)?
4. Per-identity API keys (any driver key can act as any driver today).
5. A real Delhi district GeoJSON: which file and licence. I need your OK to download.
6. Foreign-feed ledger: shorten the ledger window for external sources, or accept about
   1 h?

## Day 4 review — fix & polish (15 Dec 2026)

### Decisions applied
- **Pack cost:** ₹20,000 (assumption: ~2 kWh × ₹9–10.5k/kWh, EAI 2W/3W estimate), one
  parameter (`ledger.money.pack_cost_rupees`) read by the ledger, scores, company view and
  calculator. The ₹45,000 placeholder is gone. Every ₹ figure scales by 20/45 (×0.444):
  ledger rows ₹85.7 → 38.1 lakh (baseline May) etc.; coins cost 14.8× driver wear
  (ratio unchanged); dev DB ledger repriced ₹50,609 → ₹22,493 (`scripts/reprice_ledger.py`).
- **Config types:** `params.yaml` and `sim.yaml` load through pydantic models. Floats stay
  floats; counts refuse fractions (`tests/test_config.py` catches the 0.3 → 0 bug).
- **Wear ledger window stays hourly.** Wording: "the wear ledger updates hourly as data
  arrives; integration = a short pilot at a few stations."
- **Auth:** per-identity keys and a demo login (`POST /v1/auth/login`, signed tokens; driver
  bound to a driver_id, shop to a station_id, company sees all). Production plugs into
  Battery Smart's phone + OTP login; we don't build our own production auth.
- **Intents:** loyalty only, off in the forecast by default (MAE 1.41 → 1.87 at 60 %).
- **Coins:** engagement, partner revenue and the closure-notification channel; not a
  forecast or wear lever.
- **Districts:** Delhi's 13 districts from OpenStreetMap (ODbL, "© OpenStreetMap
  contributors" in every live frame), plus "Outside Delhi (NCR)" (`docs/data-sources.md`).
- **Mentor questions:** `docs/questions_for_mentors.md` (24 h share, chemistry, pack cost
  and life, remote charger control, packs per station vs swaps, opening hours).

### Limitation: baseline stranding is a simulator stock artifact
The simulated baseline strands 513 drivers in 14 days at 20k packs. That comes from too
few packs per driver in the simulated world, not from anything we know about Battery
Smart. High-stock sensitivity (5k × 7 d, seed 1042, same 1,852 drivers and 30 stations):

| packs | baseline stranded | scheduler stranded | partial (base / sched) | wear cut |
|---|---|---|---|---|
| 5,000 | 13 | 4 | 336 / 336 | 26.4 % |
| 5,500 | 49 | 30 | 693 / 529 | 29.8 % |
| 6,000 | 6 | 1 | 265 / 276 | 32.2 % |
| **7,000** | **0** | **0** | 0 / 26 | **35.3 %** |
| 8,000 | 0 | 0 | 0 / 0 | 37.4 % |

Stranding is noisy and not monotone in stock (5,500 > 5,000). With enough stock that the
baseline strands no one, the cut is 35.3 %. Pitch wording: "never strands more than
today's charging".

### Current-hour fallback fix (validated on 5k × 7 d, seed 1042)
Packs on a charger now count as supply from their real ready time (supply at slot end),
and the charger-bound test uses hours until the slot ends.

| run | stranded | partial | fallback station-hours | wear cut |
|---|---|---|---|---|
| baseline | 13 | 336 | — | — |
| scheduler before | 4 | 336 | 486 / 4,500 (10.8 %), 340 at slot 0 | 26.4 % |
| scheduler after | 6 | 432 | 140 / 4,500 (3.1 %), 56 at slot 0 | **30.5 %** |
| after, spare 3 | 6 | 330 | 146 | 30.2 % |

The stranding rule holds (6 ≤ 13; dev seed 7: 300 ≤ 321). Partial swaps rise 336 → 432
at the default spare of 2; spare 3 brings them back to 330 for 0.3 points of cut
(decision needed). Headline re-run batch queued: `make headline` (not started; runs only on
"run headline").

### Capacity advisor
Judged on service only: partial + stranded ≤ max(1, 0.5 % of attempts) and wait p95 ≤
5 min; fallback hours are information. STN0021: "no change" (62 fallback hours, 0 partial,
0 stranded). STN0008: +58 packs (330 partial, wait p95 65 min). STN0017: +1 charger or
+3 packs or spare floor 3.

### Dynamic fleet
Company registry endpoints (`POST /v1/company/fleet/commission`, `/{id}/retire`,
`/{id}/move`, `GET /fleet`) queue commands that the live simulator applies on its next tick
and persists (`fleet_events`, `batteries.status`). The sim can generate fleet events (new
packs; PULL_FOR_SERVICE when true SoH < 80 % or on a fault), off by default. Retired packs
send one RETIRED reading, leave every live view, stop ageing and keep their history; the
ledger reloads its registry when the fleet changes. Test: +500 / −200 during 2k × 2 d,
shelves, plans, telemetry and the live Redis view all agree (`tests/test_fleet.py`).
Dev run with events on (2k × 2 d, high rates): 23 commissioned, 5 retired, 0 stranded.

### Live map payload
District frames are compact (columns, integer 1e-4° grid, deltas, full every 20 frames).
Busiest-district frame at the 5,000-point cap: 511 KB → 134 KB raw / 44 KB deflated (full),
7 KB / 3 KB per delta. Not re-measured in Docker; msgpack not added (no client needs it,
deflate already gets under 100 KB).

### Forecast P90
1 h windows used z 1.2816 (normal) and covered 0.887. An empirical (split-conformal) z
fitted on the dev seed (`forecast.z90_short` = 1.406) gives **0.905** on the headline seed
(May and Dec). The 4 h horizon is unchanged (0.909). The scheduler's own P90 is unchanged.

### 270k: honest status and sizing
It does not clear on one laptop. Per-worker throughput measured in Docker: 1 worker
~6.6k msg/s; 3 workers 12.5–13.6k msg/s while draining (4.2–4.5k each), then 9.1–10.9k
(3.0–3.6k each) once TimescaleDB, the simulator and the scheduler compete for 12 cores.
Estimate for 270k at a 30 s cadence (9,000 msg/s steady, 2× headroom for catch-up =
18k msg/s): ~6 ingest workers at ~3.3k msg/s, on a TimescaleDB host of its own (8+ cores,
fast SSD; ~2.4 GB RAM was used at peak). This is an estimate, not a measurement. Pitch:
"50k live on a single laptop"; never "270k works".

### Dependencies
websockets, psutil and pyarrow are in `pyproject.toml` and `uv.lock`. `uv sync` was not run
on the host (uv is not installed there); the Docker images install them.


### Personalised nudges (5k × 7 d, seed 1042, scheduler + partial offer)
Three optional offers, made only when they help, rules at `GET /v1/driver/{id}/nudges/rules`,
daily cap 15 coins, per-driver acceptance learnt with a Beta(1, 2) prior (stop asking
below 10 % after 5 offers). Drivers' hidden willingness ~ Beta(2, 3), mean 0.40 (assumption).

| | without nudges | with nudges |
|---|---|---|
| stranded | 7 | **0** |
| partial swaps | 400 | **301** |
| 70 % offers made / accepted | 368 / 102 | 281 / 18 |
| minutes waited for a full pack | 3,614 | 3,883 (+7 %) |
| alternative-station offers made / accepted (load moved) | — | 179 / 61 |
| swap-before-rush offers made / accepted | — | 10,417 / 4,110 |
| drivers asked / skipped as unresponsive | — | 1,825 / 53 |
| nudge coins per driver-day | — | 0.98 |
| swaps | 30,753 | 31,334 (+1.9 %, early swaps) |
| wear cut vs baseline | 30.8 % | 30.0 % |

Nudges are a service lever (no one stranded, a quarter fewer partial swaps), not a wear
lever: early swaps cost 0.8 points of the cut. Rush offers are frequent (~1.5 per driver
per day of the week); tighten `nudges.rush_soc_margin_pct` if that feels like spam.

## Session 5 (15 Dec 2026)

- **Spare packs stay 2** (ADR-008): on dev seed 42, spare 3 leaves partial swaps at 143 vs
  baseline 90 (spare 2: 149), so the rule fails.
- **Battery ids:** namespaces (seeded `BAT000123`, API `BATA000001`, simulator `BATS000001`);
  the API allocator is an atomic Redis counter that restarts above Postgres after a wipe.
  Test: simulator and API adding packs concurrently, all ids unique.
- **mypy** is a dev dependency (`[tool.mypy]` in pyproject): 21 → 17 errors in `src/`
  (mostly Optional attributes in the scheduler; no runtime bugs found). `uv.lock` was not
  regenerated (no uv on the host).
- **Twin demo backend:** `scripts/demo_record.py`, `/v1/demo/*`, `/v1/drivers/{id}/notifications`,
  `demo/scenario.yaml`, `demo/schedule.yaml`, `demo/director_day{1,2,3}.yaml`. Mini
  recording (2k × (3 + 3) d, ~24 s per side) committed as `demo/recordings/mini`:
  | side | ₹ lost (3 d) | stranded | wasted trips day 2 | minutes waited |
  |---|---|---|---|---|
  | baseline | see `meta.json` | 0 | 66 | 990 by day 2 |
  | Guardian | 38,441 by day 2 (baseline 58,869) | 0 | 41 | 949 by day 2 |
  | Guardian, no notifications | 38,488 by day 2 | 0 | 73 | 1,396 by day 2 |
  The closure station is a typical one (median habitual drivers): closing the busiest
  station in a 12-station world stranded ~1,750 attempts on both sides (stock limit).
- **Capacity advisor** published to the company API (30 stations, `GET /v1/company/capacity`).
- **Fleet end to end in Docker** (fresh 20k stack, `scripts/fleet_e2e.py`): +50 packs at
  STN0005 and 20 retired at STN0007. After 31 s all 50 were on the shelf and in the station
  plan; 0 retired left on shelves; registry 20,030 active / 20 retired; live total
  20,000 → 20,030.
- **Compact frames in Docker:** permessage-deflate negotiated. Busiest district (9,173 packs,
  5,000-point cap): full frame 147 KB raw / 37.5 KB deflated, median update 10 KB / 3 KB.
  City 15 KB / 2.6 KB, station 20 KB / 2.3 KB.
- **Bug found and fixed:** every live frame errored since the pack-cost change (live totals
  read a renamed key). Now guarded by a test.
- **Dead code:** no unreferenced functions in `src/`; the intent-forecast and coin paths are
  flag-guarded and referenced by the docs, so they stay.

## Overnight chain results = v1 final baseline (Session 5 chain, 15 Dec 2026)

Status: **finished** (17:23 → 22:33 IST, exit 0; `data/overnight.log`). Twin demo 9 min 50 s
(sides in parallel), headline 6 runs 5 h. Headline published to `/v1/experiments/latest`
(`3fb139d87fd2`, day4-review-headline); twin demo to `experiments` as `twin-demo`.
Recording size: `demo/recordings/full` 472 KB (3 gzipped sides + meta).
v1 headline: wear cut May 34.6 % (advisory 60 % 31.2 %), Dec 33.6 % (30.5 %); stranded 426
(advisory 398) vs baseline 513; partial swaps 6,908 (7,016) vs 7,781. The v1 world is
replaced by Simulation v2 from Session 6; these numbers stay as the v1 reference.

### Twin demo recording (20,000 packs, seed 2026, 14-day warm-up from 2026-04-20, demo from 2026-05-04) — measured
Closure: STN0046 on day 2 (57 habitual drivers), neighbour STN0058. Wall time per side (s): {'baseline': 336.5, 'guardian': 579.9, 'guardian_no_notify': 577.6}.

| side | day | rupees_lost | stranded | packs_full | partial_swaps | wait_min | wasted_trips |
|---|---|---|---|---|---|---|---|
| baseline | 1 (cumulative) | 284443.0 | 160.0 | 12448 | 252.0 | 0.0 | 0.0 |
| baseline | 2 (cumulative) | 561205.0 | 285.0 | 12464 | 580.0 | 810.0 | 54.0 |
| baseline | 3 (cumulative) | 822051.0 | 438.0 | 12460 | 831.0 | 810.0 | 54.0 |
| guardian | 1 (cumulative) | 179866.0 | 106.0 | 1322 | 182.0 | 1030.7 | 0.0 |
| guardian | 2 (cumulative) | 354505.0 | 221.0 | 1340 | 334.0 | 3147.9 | 21.0 |
| guardian | 3 (cumulative) | 518878.0 | 336.0 | 1352 | 509.0 | 4214.5 | 21.0 |
| guardian_no_notify | 1 (cumulative) | 179866.0 | 106.0 | 1322 | 182.0 | 1030.7 | 0.0 |
| guardian_no_notify | 2 (cumulative) | 354694.0 | 221.0 | 1413 | 342.0 | 3666.9 | 55.0 |
| guardian_no_notify | 3 (cumulative) | 519099.0 | 323.0 | 1441 | 505.0 | 5060.4 | 55.0 |

### Headline re-run (20k × 14 d, seed 1042, current code, spare packs 2) — measured

| run | wear (truth) | cut | stranded | partial |
|---|---|---|---|---|
| seed1042_h5_advisory60 | 2839.9 | 31.2 % | 398 | 7016 |
| seed1042_h5_baseline | 4129.9 | — | 513 | 7781 |
| seed1042_h5_dec_advisory60 | 1893.3 | 30.5 % | 398 | 7016 |
| seed1042_h5_dec_baseline | 2725.4 | — | 513 | 7781 |
| seed1042_h5_dec_scheduler | 1809.3 | 33.6 % | 426 | 6908 |
| seed1042_h5_scheduler | 2702.1 | 34.6 % | 426 | 6908 |

## Session 6: Simulation v2 (world and agents), 16 Dec 2026

Built `src/bg/sim/v2/` (hidden truth): OSM cities as config (Delhi, Gurugram), corridors,
homes, driver bots (3 segments, trait-category personalities, pairs on e-rickshaws, trust +
word of mouth, logit choices, safety, evening pack log), shop bots, events framework with
affected sets, Parquet story log + `/v1/sim/bots/{id}/story` (sim_only), runtime + static
hidden-truth wall. Design: `docs/sim_design.md`, ADR 009. Sources: `config/sources.yaml`
(69 parameters: 23 sourced, 46 assumed).

### Validation (Delhi, 5k packs x 7 d, seed 42, from 2027-02-01, baseline)
1,001 drivers, 30 stations. Table: `docs/figures/sim_v2/validation.md`; figures alongside.
Main gaps against sources: visits in 11-17 are 56 % (86 % *prefer* it); 2W riders make
1.3-1.5 visits/day (sources say 3-5: with a 2.56 kWh pack at 28 Wh/km that needs swaps at
~70 % charge); median 22 visits / 40 packs per station-day (operator article ~40 swaps).

### v1 -> v2, baseline vs Guardian (5k x 7 d, seed 42, February 2027, same wear metric)

| world | wear baseline | wear Guardian | cut | stranded b/G | partial b/G | ran out on road b/G |
|---|---|---|---|---|---|---|
| v1 (bbox, random walk) | 376.9 | 264.6 | 29.8 % | 0 / 0 | 56 / 131 | n/a |
| v2 (Delhi, bots) | 316.7 | 203.2 | 35.8 % | 66 / 66 | 59 / 229 | 3 / 5 |

Runs: `data/sim_v2/{v1_baseline,v1_scheduler,v2_delhi_baseline_s42,v2_delhi_scheduler_s42}`.

## Session 7, Part A: fixes (Delhi v2, 5k x 7 d, Feb 2027)

| step (seed 42 unless noted) | baseline wear / partial / stranded (06:00-08:30) | Guardian wear / partial / stranded (06:00-08:30) | cut |
|---|---|---|---|
| Session 6 | 316.7 / 59 / 66 (21) | 203.2 / 229 / 66 (n/a) | 35.8 % |
| A1 pair-aware planner | 316.7 / 59 / 66 (21) | 208.7 / 115 / 66 (19) | 34.1 % |
| A2.1 drivers know hours, lunch, evening top-up | 321.4 / 68 / 22 (5) | 215.8 / 38 / 23 (7) | 32.9 % |
| A2.2 + 24-hour morning floor + evening notice | 321.4 / 68 / 22 (5) | 215.7 / 33 / 22 (7) | 32.9 % |
| report, seed 1042, all fixes | 321.9 / 23 / 9 (7) | 212.7 / 85 / 9 (8) | 33.9 % |

Acceptance (Guardian partial <= baseline + 10 %, stranded <= baseline): seed 42 passes
(33 <= 75, 22 <= 22); **seed 1042 fails on partial swaps (85 vs 23)**, stranded passes.
Morning stranding: Guardian 7-8 vs baseline 5-7; the floor did not move it.
A3: all source URLs match the Session 6 list (config/verified_sources.txt + test); the
11-17 window values are now assumptions (A5). A4 sweep in docs/questions_for_mentors.md.
A6: .venv rebuilt from `uv sync --all-groups`; suite passes.

## Session 7, A1 follow-up: partial swaps (frozen at 8d7c7e1)

Noise and diagnosis on tuning seeds 43-47 (`data/sim_v2/noise/report_final.md`): baseline
18.0 partial swaps per 1k pair-swaps (3.8-29.9); Guardian 28.7 before -> 22.0 after
(5.5-36.5). Excess causes before the fix: planned too late 75 %, stock-out 15 %, pair split
9 %, reserve 0 % (pair-share error 0.02). Fix: ADR 011.

Report seeds (Delhi, 5k x 7 d, Feb 2027):

| seed | wear cut | partial b (per 1k pairs) | partial G (per 1k pairs) | stranded b / G | 06:00-08:30 b / G | travel min/visit b / G | valve on-switches |
|---|---|---|---|---|---|---|---|
| 1042 | 32.2 % | 23 (4.37) | 15 (2.85) | 9 / 7 | 7 / 4 | 12.3 / 12.2 | 68 |
| 2042 | 31.8 % | 13 (2.50) | 12 (2.31) | 13 / 7 | 11 / 5 | 13.8 / 13.7 | 48 |
| 3042 | 30.8 % | 593 (105.1) | 846 (147.2) | 235 / 412 | 11 / 12 | 15.0 / 16.3 | 60 |
| 4042 | 32.0 % | 57 (10.35) | 77 (13.96) | 20 / 28 | 7 / 10 | 13.2 / 13.3 | 45 |
| 5042 | 31.4 % | 143 (25.78) | 174 (31.33) | 36 / 32 | 25 / 18 | 17.2 / 17.0 | 86 |

Mean wear cut 31.6 % (30.8-32.2). Per 1k pairs: baseline 29.6, Guardian 39.5 (limit 32.6)
-> **fails**; worst seed 1.40x baseline (limit 1.5x) -> passes. Stranded: baseline 62.6,
Guardian 97.2 -> **fails**, driven by seed 3042 (a stock-starved world: baseline itself has
593 partials). Valve: 6.4-12.3 on-switches per day.

## Session 7, A1 attempt 2 (ADR 012): FAIL, see docs/acceptance_log.md
Service-first planner frozen at 434bee0. Fresh seeds 6042-10042: partial swaps per 1k pairs
14.50 vs baseline 12.29 (limit 13.51), seed 9042 at 2.0x; stranding passes (148 vs 166);
wear cut 31.0 %. Margins +2/+3 did not help. Setting to be chosen together.

Backlog: queueing at stations (real waits instead of travel minutes) -> Session 8, live engine.

## Session 7, Part B start (B1-B4) and A1 close-out
- **A1 closed:** frozen at 434bee0, margin +1 (docs/acceptance_log.md). Seed 9042
  (understanding only): Guardian 87 partial swaps vs baseline 46; chargers were not
  saturated at peak (29-63 % busy at 11-15 h at the top stations), so spare packs were not
  crowding out cover packs. The excess is "planned too late" at STN0024 (+25, 24-hour, 19
  chargers) and STN0000 (+15): the midday peak ran above the forecast cover. STN0029: +1.
- **Data:** tuning seeds 43-52, Delhi 5k x 21 d, Guardian + learning nudges + telemetry
  (`data/sim_v2/partb`). Held-out = last week (offers: last 30 %, see below).
- **B1:** `scripts/learn_b1.py`; demand and next-swap time beat their baselines; next
  station ties, acceptance and remaining life do not, so their baselines stay in use.
- **B2:** figure `docs/figures/b2_price_learning.png`; price error barely moves (0.55 ->
  0.53 median |log| error) because a driver gets 5-7 answers in 3 weeks and offers stop
  around day 9-12 when the coin budget is spent. The week-3 drop in testing spend is the
  budget, not learning.
- **B3/B4:** `src/bg/learn/` (toolkit, guardrails, coins, spend sheets), ADR 013,
  tests/test_learn.py.
- **Next session:** B5 (with partial swaps and stranding), B6, B7 stock-move advisor;
  Part B acceptance on fresh seeds 11042-15042.

## Session 8 (part 1): decisions, willingness realism, long-run learning world
Frozen at 9bdd482 before the fresh long seeds. Sections 5-6 (B5-B7, projection) next.
- **Switched:** T1 on; T2 off (flag kept); evening packs off (budget share 0); remaining
  life dropped from claims (straight line kept, "needs months of history"); look-ahead
  redirect (T1 arrivals, promise checked) and best-time messages on; redirect radius 5 km.
- **Realism (ADR 015):** willingness drifts, novelty, disappointment, bad days.
- **Learning (ADR 013 amended):** grouped prior + recency (tuned on long seeds 60-61:
  within-group sd 0.8, forget 0.95/day); offers log today's drain, hour and type.
- **Next-swap window:** split-conformal on the last training days; on the long fresh world
  (last week held out) it holds 70 / 76 / 76 % of swaps (raw 61 / 67 / 70 %).
- **Long world** (Delhi 5k x 90 d, Feb-May 2027, Open-Meteo 2026 weather; 5k because the
  2k world has no stations within 5 km of each other). Fresh long seeds 21042-23042:
  price error (drivers with answers) week 1 -> 13: individual 0.64 -> 0.53, grouped 0.70 ->
  0.58, grouped + recency 0.70 -> 0.59; acceptance log loss 0.54 -> 0.52 / 0.536 / 0.531.
  Offers 716-1,539 per run (0.7-1.5 per driver in 90 days); coins 1.4-2.8 per driver-day;
  broken promises 6-12 per run; wear cut by month 40-46 %. Figure:
  docs/figures/long_learning_fresh.png.

## Session 8 (part 2): floor, long-world explanation, ripples, habit nudges, frontier
- **Long-world wear cut explained (long seed 60).** Days 1-14 of the 90-day world cut wear
  36.9 %; the 14-day world on the same seed cuts 37.1 %, so the long world is not a
  different world. Switching flags back one at a time moves it little (nudges off 37.4 %,
  T1 off 37.9 %); a May start gives 37.8 % and seed 16042 gives 38.2 % at 14 days, so it is
  not season or seed. Monthly mean temperature (Feb 19.5, Mar 25.3, Apr 29.9 C) does not
  track the cut. Run length does: cumulative cut is 30.2 % at day 7, 36.9 % at 14, 41.2 % at
  30, 43.0 % at 60 and 43.7 % at 89, while the fortnight-by-fortnight cut is 36.9 % then
  flat at 44.6-45.0 %. The first days run as baseline until the forecaster has history, so
  short runs dilute the cut; the earlier 31 % was a 5k x 7 d number. Steady state is about
  45 %. Money claims use the 14-day frontier numbers, stated as a share of the ceiling.

## Session A (2026-12-18/19): measurement rules, model changes, frontier rerun
- **Rules first:** 21-day runs, steady state after day 14, oracle floor in every run,
  normal vs stress worlds by Tukey fence on baselines (stress = seed 48), queue handover
  2.0 min (sourced). Logged before any Guardian result.
- **Model changes:** late-reservation handoff with 45-min hold and readiness check
  (ADR 018), incentives with coin taper and habit value (ADR 019), drivers learn by EWA
  with life events (day off, plan delay) and end-of-shift fatigue (ADR 020), weighted
  routing (ADR 021), shared reserve and field-team flag in the planner, normal/stress
  worlds (ADR 023). Broken reservations down from 12-23 to about 6 per run.
- **Frontier:** pass 1 (43-45, levels 1-15), pass 2 (43-52, levels 1-8), reactive-shop case,
  shared-reserve A/B. The oracle check was corrected before choosing (acceptance log).
- **Proposed operating point: level 4** (q 0.80). Normal worlds: wear cut 40.4 % (92 % of
  ceiling), stranded 223 vs baseline 235, partial 14.97 vs 13.86 (limit 15.25), peak P90
  wait 0.2 min; nudges off at the same level cut 41.0 % but partial 19.05 and peak wait
  1.3 min. Coins INR 30k vs saving INR 400k per run, tapering 13.6 -> 5.9 INR per driver
  per week. Worst shop -42 % income; ~3 shops lose over 10 %, mostly structurally weak.
- **Open for review:** reactive shops fail the partial rule at every level; shared
  reserve gives nothing and stays off.

## Where the project stands (2026-12-19)
- Session A done; **waiting for the user's review of level 4**. `config/params.yaml`
  still holds the Session 8 operating point (level 1) until approved.
- Next: Session B (docs/next_session.md): blind test B5-B7 on registered never-used seeds
  11042-15042 plus the two-year physics projection, the year world with monthly shop
  income, then the graph demand test.
- Rules for every session: CLAUDE.md. Ready / not ready: docs/readiness.md. Claimable:
  docs/claims.md (none approved yet).

## Session 9, Part 1 (2026-12-19): realistic fleet and credibility checks
Code: ADR 024 (2.7 packs per driver, stations = drivers / 42), `scripts/part1_probe.py`
(probes, oracle ceilings with real charger counts), `scripts/part1_report.py` (tables,
terminal correction, chart). Level 4 set as interim. Runs: data/sim_v2/p1 (gitignored).
- **Fleet fix:** 270k/100k has no verified URL, so it is labelled an assumption. At 5,000
  packs: 1,852 drivers, 44 stations, ~3,426 packs on vehicles (1.46 total / on-vehicle).
- **Throughput:** 40.2-40.7 visits per station-day once stock is adequate (46-49 in the
  starved 5,000 world, because drivers retry).
- **N_min = 8,000 packs** (4.3 per driver), seeds 43-44; seed 45 has a demand surge that
  fails one station at every stock level. **The 5,000-pack (2.7 per driver) world is not
  feasible in this simulator:** the baseline fails 34 % of visits over 21 days.
- **Sweep (terminal-corrected wear cut, share of operational ceiling, failed visits b/G):**
  1.0x 35.4 % (95 %) 1.13/1.23 %; 1.1x 38.8 % (97 %) 0.99/1.02 %; 1.25x 42.5 % (98 %)
  0.79/0.77 %; 1.5x 46.0 % (97 %) 0.62/0.68 %; 2.0x 48.4 % (92 %) 0.49/0.56 %. 2.7 world:
  5.4 %, failed visits 34.0 -> 19.3 %.
- **Terminal state:** Guardian ends with ~860-1,200 ready packs against 4,560-12,560 for the
  baseline. The restore correction costs only 0.5-0.8 wear points, but the electricity not
  bought is INR 77k-237k per run at INR 9/kWh: a one-off stock difference that Part 2's net
  INR must not count as a saving.
- **Charge handed over (N_min):** >= 98 % for 99.52 % (baseline) vs 99.37 % (Guardian);
  Guardian hands out more 90-98 % packs (0.18 vs 0.08 %).
- **Baseline wear at N_min:** calendar at >= 90 % 64.8 %, calendar < 90 % 28.0 %, cycling
  7.2 %; Delhi Feb temperatures below 25 C lower calendar wear by 11 % vs 25 C.
- **Ceilings:** physical (unlimited chargers, real charge time) and operational (real
  charger counts) agree within 0.1 point from N_min up: chargers seldom bind.
- **Chart:** docs/figures/p1_wear_vs_hours_full.png (N_min world, baseline plug-in delay
  0 / 10 min / 2 / 6 / 12 h): wear cut 35.6 % at 14.3 h >= 90 % per pack-day, down to
  19.4 % at 6.9 h; Guardian stays at 93-96 % of the operational ceiling.
- **Independent degradation validation:** not run (no network); plan and pass rule in
  docs/degradation_validation.md; user to download the three datasets.
- **Codex prep:** AGENTS.md, scripts/codex_setup.sh, scripts/fetch_data.sh; wall test also
  scans scripts/learn/ and any path in BG_WALL_PATHS.

## Where the project stands (2026-12-19, after Session 9 Part 1)
- Stopped after Part 1 as the brief says. **Decision needed:** which world is the headline
  world. 2.7 packs per driver cannot serve the drivers in this simulator (34 % failed
  visits), so either the ratio, the charger sizing (0.35 per stocked pack) or the visit rate
  is off; N_min (8,000 packs, 4.3 per driver) is the smallest world the baseline serves.
- Next: Part 2 (economic frontier) on the world the user picks; then Parts 3-5.

## Backlog ownership (Session 10, Part 0.3)
- **Moved to Codex** (branch `codex/learning`, folders in `AGENTS.md`): the old Session 9
  Part 5b/5c learning items: expert teacher (hindsight optimiser labels), action-value
  model, DAgger loop, learning curve.
- **Claude Code keeps:** persona registry, the demo world, the four-system comparison and
  the what-if planner.

## For Codex (Session 10)
- **Forecast scenario API** (read-only): `BrainPolicy.sample_demand_scenarios(station_ids,
  start, horizon_h, n, seed)` → array (stations, n, horizon_h) of packs per hour; the
  function form is `bg.brain.forecast.sample_demand_scenarios(fc, ...)`. Drawn only from
  Guardian's own forecast (P50 seasonal path + a block of the station's recent hourly errors;
  P10-P90 band spread when a station has too few errors), never simulator truth. `start` is
  the local hour. Covered by `tests/test_hidden_truth.py::test_scenario_api_sees_no_world`.
- **Requested simulator hooks (docs/learn_report.md "requests")**: not done. The branch
  `codex/learning` is not on origin (only `main`), so the requests could not be read.
  Push the branch and they will be implemented on `main` behind flags.
- **Lost demand (censoring)**: brain flag `lost_demand` (default off) adds failed visits,
  partial-pack shortfalls and redirected drivers to the forecaster's history, so the
  scenario API also sees them. The world calls `policy.on_lost_demand(world, station, now,
  kind, amount)` (guarded view) on any policy that defines it; a learned proposer can listen.
- **Lane A scenario-MPC** (taken over from Codex): brain flag `mpc` (default off),
  `src/bg/brain/mpc/` (`docs/brain/mpc.md`). Per station: scenarios from
  `sample_demand_scenarios` -> HiGHS MILP over 12-24 h -> apply the first step -> replan
  every 10 min; knobs in `param_space.yaml`. Registered for Session 11 (Lane A).
- Proposer interface for a learned brain: `docs/brain/proposer_interface.md`.

## Where the project stands (2026-12-20, after Session 10)
- Stopped after Part 2, as the brief says. Report: `docs/reports/SESSION10_REPORT.md`.
- Guardrail-passing candidate (development): level 3 at N_min, 34.8 % wear cut. Nothing has
  passed a registered blind test.
- Built but not run (Session 11 registered): level 4R rush-hour lock, Lane A scenario-MPC,
  lost-demand comparison, brain ablation, World v3 before/after.
- Chargers per pack stays 0.35 until mentors give the real number (then a new registered
  rerun of the affected checks).
- Open: Codex's hook requests (branch
  not pushed); validation datasets not downloaded.
- Station lists (raw and cleaned, Delhi and Gurugram) are not in the repo, at the user's
  request: World v3 needs the raw list in `data/external/stations/`, then `uv run python
  scripts/build_v3.py delhi` (and `gurugram`). Codex cannot run v3 without it.

## Where the project stands after the Codex routing work

- `codex/nudge-routing` starts from the pushed Session 10 `main` (`fcdf4aa`). The learning
  branch is also on GitHub at `21906ff`. The latest Session 11 handoff is in the user's note.
- The nudge engine checks the on-road reserve before ranking immediate and look-ahead
  redirects. Immediate redirects check posted hours at estimated arrival. Routing and
  detour estimates use v3's public traffic factor when available (ADR 021).
- Hand-authored tests cover usable alternatives, no reachable stock, closing during
  transit, and midnight arrivals. Paired effects on service and wear are pending.
- The local Delhi and Gurugram station CSVs are available as ignored inputs. The World v3
  stock-allocation fix, driver-minute service rule and registered batches remain with Claude Code.

## Codex follow-up: stock held for bookings

- Immediate redirects now check full stock available after packs held for other drivers
  are deducted. The hold is tracked from Guardian's own promises and follows the
  existing booking, slot, relocation, handoff and release events (ADR 021).
- Decision tests cover both shops in a redirect, sufficient stock after holds, hold
  timing, no-shows, and changes to existing bookings. This gives the proposed cluster
  planner an eligibility check for deciding which station can accept another driver.
- Paired validation of the change is pending. The cluster planner is still proposed.

## Codex follow-up: look-ahead feedback and hourly demand

- The nudge engine skips look-ahead offers for drivers with a confirmed booking. Its
  offer log now records the estimated road distance, the driver's reply, and whether
  their first completed swap in the observation window was at the proposed shop.
  No observed swap, a pending window, and a superseded window are recorded separately.
- A global LightGBM Tweedie station-hour backtest uses completed pack handouts, lagged
  counts and calendar features. It fits on early hours, calibrates P10–P90 intervals
  on a separate block, and scores later hours against last week and the seven-day
  seasonal mean. Rush hours are supplied before scoring.
- The backtest reads existing run output through `uv run python -m scripts.learn.forecast_backtest`.
  Split indices count complete local clock hours from the logged start. The replay
  drops partial clock hours at the start and end of a run.
- Hand-authored cases cover redirect decisions and observed outcomes. The forecast
  backtest has been exercised on synthetic data. Real-log forecast evaluation and
  held-out driver calibration remain pending.

## Codex follow-up: offline planning and learning

- Parts 5 and 11: the joint cluster prototype plans charge starts and eligible offers
  together on observable inventory. It moves expected pack demand using follow-through
  probabilities, preserves a caller-supplied service floor, and checks destination stock
  against full potential inbound demand. Separate arrival slots, posted closures, and
  charger outages have hand cases. Existing charges must remain feasible under the
  supplied capacity schedule. The prototype plans starts for current stock. Live policy
  wiring, returned-pack replenishment and paired comparison with the champion are pending.
  The offline `cluster_replay` command accepts supplied probabilities or estimates them
  from recorded offers and compares the joint plan with charging-only at the same snapshot.
- Part 6: the offline LightGBM student copies the station MPC's first starts by slots to
  full. It uses the MPC's forecast scenarios, rush mask and observed stock. It limits
  its proposal to available chargers and waiting packs. The snapshot replay checks
  agreement and decision time on held-out runs. The evidence here uses synthetic cases.
- Part 8: look-ahead offers and confirmed bookings now share a cumulative count of
  projected pack commitments. A reported broken promise records arrival separately from
  the swap outcome. The backtest fits a follow-through model from completed observation
  windows, calibrates on out-of-fold predictions grouped by driver, and reports reliability
  on separate drivers. Its target is a completed swap at the offer's destination.
- Part 13: the backtest predicts six timing windows from recorded habit and live-drain
  checks plus past swaps. It keeps long waits, excludes observation windows cut off by
  the end of the record, and compares false-imminent calls and no-swap-today predictions
  against live drain. Busy days can be supplied before scoring. The station shortlist
  uses previously observed stations and the driver's registered station.
- Replay commands and input schemas are in `docs/brain/offline_learning.md`. The cloud
  checkouts have the station inputs. Run exports (`bots.npz`, `offers.jsonl`, `arrivals.npz`)
  are still needed for recorded-data evaluations. The worktree passed the 220-test
  non-integration suite, synthetic export replays, and synthetic cluster checks. Forecast
  accuracy, offer calibration, and paired wear and service effects remain pending.

## Codex loop

- The opt-in read-only audit and its synthetic example are ready. The honesty check
  awaits paired recorded simulator outputs. Loop progress is in `docs/brain/codex_log.md`.
