# ADR 024: Fleet ratio per driver, station throughput ~40 visits a day

Date: 2026-12-19 (Session 9, Part 1.1-1.2). Status: accepted (realism fix, every policy).

## Context
- `config/sim.yaml` cites ~270k packs : ~100k drivers. Simulation v2 divided the driver
  count by (1 + share of e-rickshaws), i.e. it read 2.7 as total packs ÷ packs on vehicles.
  At 5,000 packs that gave 1,001 drivers: 5.0 packs per driver, with 3,149 packs (63 %) on
  shelves. That is about 3.7× too much shelf stock if 2.7 is per driver.
- The 270k / 100k figure has no URL in `config/verified_sources.txt`. It is an
  **assumption** until a source is found.
- With 30 stations the old world averaged ~25-31 driver visits per station-day; our own
  validation reference is ~40 swaps a day at a partner station (evreporter,
  `config/sources.yaml`).

## Decision
1. **2.7 packs per driver** (`world.v2_packs_per_driver`). At 5,000 packs: 1,852 drivers,
   ~3,426 packs on vehicles (3W carry a pair), ~1,574 on shelves; total ÷ on-vehicle ≈ 1.46.
2. **Stations = drivers ÷ 42** (`world.v2_drivers_per_station`), calibrated so a station
   averages ~40 driver visits a day (5,000 packs: 44 stations). This replaces the
   1,600-station ratio in v2: with it and our drivers' swap rate (~0.9 visits per
   driver-day) a station would see ~58 visits a day.
3. `--drivers` / `--stations` on `scripts/sim_v2_run.py` fix the counts, so inventory sweeps
   change only the packs. The old world is kept only as the labelled **"over-stocked"
   point** (5.0 packs per driver, 1,001 drivers, 30 stations): Session A numbers.
4. Chargers still scale with shelf stock (`stations.chargers_per_pack` = 0.35, assumption),
   so fewer shelf packs also means fewer chargers. Flagged as a sensitivity.

## Consequences
- Every headline number before Session 9 was measured on the over-stocked world and is
  tagged "over-stocked world, development" in `docs/claims.md`.
- Visits per station-day are reported with every run (`scripts/part1_probe.py`).
