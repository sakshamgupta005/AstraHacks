# Fleet packs, partial swaps, and the hours-above-90 % sensitivity (2026-12-19)

Frozen model at HEAD 57160a3 (Session 8 freeze: level-1 operating point, habits on), run
from a separate worktree so in-progress edits were not used. Delhi, 14 days, seeds 43–47,
mean ± SD over seeds. Guardian = scheduler, level 1 (cover quantile 0.90, margin 1,
morning floor 1, spare packs 2), nudges `learn` + `nudge.habits=1`. Ceiling = oracle floor
(every shelf pack waits at its return charge and is charged at the last minute).
Scripts and raw runs: `data/sim_v2/packs_sweep/` (gitignored).

## 1. The fleet today

| | count |
|---|---|
| Total packs | 5,000 |
| Drivers (vehicles) | 1,001: 850 3W (2 packs each), 151 2W (1 pack) |
| Packs on vehicles | 1,851 |
| Packs on shelves | 3,149 (30 shops) |
| Total packs ÷ vehicles | 5.00 (shelf 3.15 + carried 1.85) |
| Total packs ÷ packs on vehicles | **2.70** (Battery Smart's public 270k ÷ 100k) |

**Ratio used in the sweep:** total packs ÷ packs on vehicles. A plain "packs per vehicle"
of 1.5 is impossible here: 3W carry two packs, so vehicles alone hold 1.85 per vehicle.
Drivers (1,001) and shops (30) are fixed; only shelf stock changes. Chargers per shop
scale with stock (`stations.chargers_per_pack`), as in the model.

## 2. Packs sweep (level-1 operating point)

| packs ÷ carried | total packs | per vehicle | wear cut | ceiling | share of ceiling | partial swaps, base → Guardian (per 1k pair visits) | stranded, base → Guardian (per 14 d) |
|---|---|---|---|---|---|---|---|
| 1.5 | 2,776 | 2.8 | 5.2 ± 0.8 % | 18.6 % | 28 ± 4 % | 4,934 → 3,363 (410 → 280) | 946 → 642 |
| 2.0 | 3,702 | 3.7 | 24.2 ± 1.4 % | 34.1 % | 71 ± 3 % | 521 → 456 (46 → 40) | 155 → 160 |
| 2.5 | 4,628 | 4.6 | 33.1 ± 1.4 % | 41.7 % | 79 ± 2 % | 189 → 214 (17 → 19) | 128 → 125 |
| **2.7 (today)** | 5,000 | 5.0 | **35.1 ± 1.5 %** | **43.8 %** | **80 ± 3 %** | 179 → 195 (16.2 → 17.0) | 115 → 109 |
| 3.0 | 5,553 | 5.5 | 38.0 ± 1.4 % | 46.4 % | 82 ± 2 % | 161 → 165 (14.5 → 14.4) | 99 → 103 |

Partial-swap and stranding counts vary a lot by seed (SD often about half the mean). The
Guardian-vs-baseline gaps from 2.0 upward are inside that noise. At 1.5 the network is
short of packs: the baseline strands ~950 drivers in two weeks and Guardian ~640.

## 3. Partial swap: definition and charge handed over

A **partial swap** is any pack handed out below `charging.full_soc_pct` = **98 %**
(`World._do_swap`). An evening pack the driver accepted on purpose is not counted.

Charge of every pack handed out, today's fleet, all five seeds together:

| charge out | < 50 % | 50–70 % | 70–90 % | 90–98 % | ≥ 98 % | total |
|---|---|---|---|---|---|---|
| baseline | 386 (0.31 %) | 246 (0.20 %) | 158 (0.13 %) | 104 (0.08 %) | 121,664 (99.27 %) | 122,558 |
| Guardian | 448 (0.35 %) | 217 (0.17 %) | 128 (0.10 %) | 183 (0.14 %) | 125,556 (99.23 %) | 126,532 |

(The < 98 % counts equal the partial-swap counters: 894 and 976.)

## 4. Sensitivity: hours above 90 % in the baseline

Baseline shelf behaviour varied via `charging.baseline_rest_min` (how long a returned pack
waits before staff plug it in). Today = 10 min. Same rest applies to Guardian's fallback.

![sensitivity](figures/sensitivity_hours_above_90.png)

| baseline plug-in delay | hours ≥ 90 % per pack-day (all / shelf) | wear cut | ceiling | share of ceiling | baseline partial / stranded | Guardian partial / stranded |
|---|---|---|---|---|---|---|
| 0 min | 15.5 / 14.1 | 35.6 ± 1.3 % | 43.9 % | 81 % | 179 / 109 | 187 / 104 |
| **10 min (today)** | **15.5 / 14.1** | **35.1 ± 1.5 %** | **43.8 %** | **80 %** | 179 / 115 | 195 / 109 |
| 2 h | 14.8 / 13.4 | 34.2 ± 1.6 % | 42.4 % | 81 % | 150 / 143 | 178 / 146 |
| 6 h | 13.0 / 11.7 | 31.5 ± 1.7 % | 39.4 % | 80 % | 237 / 202 | 174 / 186 |
| 12 h | 9.8 / 8.5 | 25.3 ± 2.1 % | 33.4 % | 76 % | 425 / 300 | 176 / 231 |

Under Guardian, packs sit at ≥ 90 % for 4.9–5.7 h per day, against 15.5 h today.
Wear cut falls about 1.7 points per hour less that today's packs sit full; Guardian stays
at 76–81 % of the ceiling throughout. Caveat: the long-delay baselines (6 h, 12 h) are not
realistic shops, as they strand many more drivers. They only show how the saving depends on
how long packs sit full.
