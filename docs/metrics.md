# Operational metrics (simulator counters)

All of these are counted in `bg/sim/world.py` and written to each run's `meta.json`.

| Metric | Exact definition |
|---|---|
| **Swap** | A driver hands in a pack and takes one out. |
| **Partial swap** | A swap where the pack handed **out** has SoC **< `charging.full_soc_pct`** (98 %) at hand-out. The driver still gets a pack (it must hold at least `min_gain` more than the one handed in), just not a full one. Also counted per local hour (`partial_by_local_hour`). |
| **Stranded** | A driver wanted to swap at an open station, but neither their first nor their second choice (home, nearest other) had a pack with enough gain. No swap happens; they try again later. |
| **Blocked by closure** | A driver on shift wanted to swap, but their home and nearest stations were closed and there was **no 24-hour station** to go to. The driver ends the shift (until its scheduled end). Counted once per blocked shift. This is never folded into "stranded". |
| **After-hours 24 h swap** | A driver whose home and nearest stations were closed swapped at the nearest 24-hour station instead (travel to it is not modelled). |
| **Drivers at 0 % SoC at the end** | Vehicles whose pack is empty when the run stops. |

## Partial swaps under the scheduler

Partial swaps happen when a driver arrives and no pack at the station is full, so the
fullest charging pack goes out. In both policies they cluster at 07:00–09:00 local
(5k × 7 d, seed 1042, 10 % 24 h: baseline 320 of 336, scheduler 326 of 336). That is the
morning rush at the 24-hour station while the others are closed, plus the first hour
after opening: demand there exceeds what any charging plan can have ready.

The scheduler is built **not to add** partial swaps: it keeps the forecast P90 plus spare
packs full, counts a charging pack only from its ETA, and charges every pack at once at
a station that is stock- or charger-bound (ADR-006). Measured: 336 → 336 (seed 1042) and
90 → 94 (seed 42). It does **not** reduce them; an earlier draft of this page said it
did, which was not measured. Headline numbers: `docs/progress.md`.
