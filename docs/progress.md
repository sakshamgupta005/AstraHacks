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

- **≥ 1,700 msgs/s sustained at 50k: MISSED as worded (1,665.5/s),** because 50,000
  batteries every 30 s only *offer* 1,666.7 msgs/s. Ingest kept up with all of it (every
  message stored, offset lag 0). At 51k (1,700/s offered) it sustained 1,701/s, and the
  3× burst sustained 5,004/s, so capacity isn't the limit. Proposed fix: state the target
  as "≥ 1,700/s offered at 51k" or "keep up with the offered load at 50k".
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

1. Decide the load-check target wording (1,700/s offered at 51k, or keep-up at 50k).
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
