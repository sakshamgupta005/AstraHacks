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

## Why the scheduler changes partial swaps

**Baseline.** Staff plug packs in only while the station is open. Packs returned in
the last hour before closing (22:00) are not full by then and stay on the shelf all night
at that SoC. The first drivers after 08:00 get the fullest of what is there, and some of
those packs are not full: the baseline's partial swaps cluster at 08:00–09:00 local time.

**Scheduler.** Overnight it charges the packs the morning needs (the P90 forecast for the
first hours after opening, plus spare packs), so they are full by 07:30. During the day it
plugs packs in against the forecast plus spares, instead of all of them, so it can make
partial swaps when demand beats the P90 forecast. Both effects are measured per local hour
in `partial_by_local_hour`; the totals and their hours are in `docs/progress.md`.
