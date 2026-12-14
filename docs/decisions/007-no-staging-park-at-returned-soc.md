# ADR-007: Park returned packs at their returned SoC; no 50 % staging

**Status:** proposed (Day 4). The rule was set in advance, and the measurement decides it.

## Context
Under ADR-006, packs the plan does not need yet wait off-charger at the SoC they came back
with (typically 15–30 %). A suggested refinement was "staging": while idle, charge waiting
packs to 50 %. Supporters expected two gains: packs reach full faster when demand arrives,
so fewer strandings and partial swaps, and a mid-SoC pack is a better partial-pack offer.
Against it: calendar ageing rises with SoC (Schimpe 2018), so staged packs age faster
on the shelf.

Rule agreed before measuring: **adopt staging only if it has fewer strandings, at a cost of
≤ 1 percentage point (pp) less wear reduction.**

## How staging was simulated
`staging.enabled=1`, `level_pct=50` (`src/bg/sim/policies/scheduler.py::_stage`). Each
refresh charges idle, compliant waiting packs to 50 % on chargers that no queue entry
needs within the next hour. A staged pack goes back to "waiting" at 50 %, not to "ready".

## Measurements
5k packs × 7 days, seed 1042, 30 s ticks. Wear is the truth model. Wear reduction is
measured against the baseline policy in the same hours configuration.

| config | policy | wear reduction | stranded | partial swaps | fallback station-hours | peak packs charging |
|---|---|---|---|---|---|---|
| 10 % of stations 24 h | parking (ADR-006) | 26.4 % | 4 | 336 | 486 / 4500 | 961 |
| 10 % of stations 24 h | staging 50 % | **13.0 %** | 1 | 360 | 892 / 4500 | 926 |
| no 24 h stations | parking | 31.4 % | 0 | 3 | 109 / 4500 | 720 |
| no 24 h stations | staging 50 % | **15.5 %** | 0 | 3 | 412 / 4500 | 735 |

Partial-pack offers made: 0 in both staging runs, because the offer is off by default.

## Decision
**Keep parking at the returned SoC.** Staging roughly halves the wear reduction: −13.4 pp
with 10 % of stations 24 h and −15.9 pp with none. That is far past the 1 pp limit.

Staging does cut strandings in the 10 % config (4 → 1), but the numbers are too small to
separate from noise on one seed. With no 24 h stations, strandings are 0 either way.

Staging also makes things worse in two places:
- Partial swaps rise (336 → 360).
- The planner falls back to "charge everything" about twice as often. Staged packs occupy
  chargers, and the plan then finds them busy.

## Consequences
- `staging.enabled` stays 0. The code stays in place, so the experiment can be repeated.
- If strandings ever matter more than wear, the better lever is the spare-pack floor.
  The Day 3 sweep (5k × 7 d) measured it: 1 spare → 4 stranded at 27.3 % wear reduction.
  The capacity advisor also targets strandings per station.
