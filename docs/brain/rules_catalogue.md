# Brain rules catalogue (Session 10 side work)

Code: `src/bg/brain/`. Every built rule is **Proposed**: flag default OFF, not tuned, not
yet tested on/off (plan: `session11_ablation_plan.md`). Smokes: seed 43, 7 days, 8,000
packs (N_min), 1,852 drivers, 44 stations, stock by demand, level 4 + nudges full, one
worker. Smoke numbers are development, one seed, and show only that a rule runs and what
it does; they are not evidence that it helps.

Inputs column: "observable" means it reads only swap records, telemetry (pack charge and
temperature), inventory, charger counts, opening hours, ambient weather and the registered
station list. `src/bg/brain/` sits under `src/bg/` outside `sim/`, so
`tests/test_hidden_truth.py` already scans it.

| name | flag | what it does | why | reason codes | inputs observable? | status | smoke result |
|---|---|---|---|---|---|---|---|
| Shield | `shield` | Forward 3 h check per open station: full + finishing in time ≥ floor; else start the fullest waiting packs. Only adds charging. | Safe-RL "shielding": a fixed check around any proposer (Alshiekh et al. 2018, https://arxiv.org/abs/1708.08611) | SHIELD_OVERRIDE | yes | Proposed | wear 361.9 vs off 361.5 (+0.1 %); failed visits 0.31 vs 0.38 %; partial/1k 3.1 vs 4.6; 2,056 SHIELD_OVERRIDE |
| B1 fallback | `b1_fallback` | No swap record for 90 min while ≥ 4 packs were expected, or 3 hourly residuals above the band: the station charges every waiting pack (today's behaviour) for 2 h. | Fail-safe default when the inputs or the forecast are not trustworthy | FALLBACK_STALE_DATA, FALLBACK_DRIFT | yes | Proposed, flag off; retune in Session 11 (cap 2 % of station-hours) | wear 415.7 (+15 % vs off); failed 0.29 %; 183 FALLBACK_STALE_DATA, 8 FALLBACK_DRIFT: the stale trigger fires often (quiet stations look stale), so the fallback charges everything there |
| B2 conformal bands | `b2_conformal` | Floor = point forecast + the station's recent residual quantile (split conformal; pooled where a station has < 48 h of residuals). | Distribution-free coverage (Angelopoulos & Bates 2021, https://arxiv.org/abs/2107.07511) | none (changes the floor) | yes (own swap records) | Proposed | hourly coverage at the 0.90 band: calibrated 0.905-0.913 vs uncalibrated 0.885-0.898 (target 0.90); with shield: wear 361.4, failed 0.38 %, partial/1k 3.3 |
| B3 newsvendor floor | `b3_newsvendor` | Per station and step, floor quantile q* = Cu / (Cu + Co). Co = wear cost per hour of one extra full pack (ledger estimator, hour's temperature) × hours until forecast demand reaches it (capped at 12 h). Cu = ₹60 at an isolated station, a third of that when an open station within 2 km holds ≥ 3 full packs (the `nudge._route` strain test). Cap 0.995, every bind counted. All costs ASSUMPTIONS. | Newsvendor critical fractile (Arrow, Harris & Marschak 1951; any OR text) | none (changes the floor); q* logged | yes | Kept as level 4R's protection floor (Session 11) | with shield + b2: wear 369.8 (+2.3 % vs off), failed 0.31 %, partial/1k 3.1; q* median 0.989, P10 0.969, P90 0.992, cap never bound; nearby alternative found in 0 % of station-steps (see below) |
| B4 deadline charging | n/a | Already present: `src/bg/scheduler/core.py:latest_starts` / `plan_station` (start each pack at its latest safe start). | | | | already present, skipped | n/a |
| B5 cold guard | `b5_cold` | Below 15 °C ambient, charge a returned pack while it is still ≥ 3 °C warmer than ambient if that cuts the low-T plating term by ≥ 1.25×; otherwise log HOLD_COLD. | Schimpe et al. 2018 low-temperature cycle term (`aging.cycle_low_t.*`) | CHARGE_WARM, HOLD_COLD | yes (pack temperature is telemetry) | Dropped (Session 10). **Same-model result, not independently validated**: the simulator's truth uses the same Schimpe constants, so any gain is the model agreeing with itself. Validation item: `docs/degradation_validation.md`, "To do: low-temperature term". | same-model result, not independently validated: wear 390.7 (+8 % vs off), failed 0.40 %; 886 CHARGE_WARM (station-steps), 32,933 HOLD_COLD. In the simulator charging warm packs early costs more calendar wear than the plating it avoids at Delhi February temperatures |
| B6 heat guard | `b6_heat` | At ≥ 35 °C between 11:00 and 17:00, drop the proposer's new starts at a station whose floor is already met (the shield re-adds any it needs). | Calendar ageing rises with temperature at high charge (ledger estimator) | HOLD_HOT | yes | Proposed | May start, with shield + b2: wear 507.1 vs May off 509.2 (-0.4 %), failed 0.34 vs 0.35 %; HOLD_HOT never logged (no station-step >= 35 C with spare full packs in this week); the change comes from the shield |
| B7 anti-flicker | n/a | Not needed while `scheduler.t2_start=0`: Guardian never stops a charge once started, so there is no on/off flicker. Revisit if stop-and-resume charging is ever enabled. | | | | already present (in effect), skipped | n/a |
| B8 event-triggered replan | `b8_surprise` | When a station's last hour misses the forecast by more than max(3, 2√forecast) packs, force the proposer's next refresh now. | Event-triggered control instead of a fixed 10-min refresh | REPLAN_SURPRISE | yes | Dropped (Session 10) | identical to off (wear 361.5): 119 REPLAN_SURPRISE but no effect, because Guardian already replans every 10-min step (forecast.refresh_min = 10). Only useful if refresh is slowed |
| B9 two-choice redirect | n/a | Already present: `src/bg/learn/nudge.py:_route` (lowest total cost shop, including a strain term). | | | | already present, skipped | n/a |
| B10 first-full-first-out | n/a | Already present: `src/bg/sim/policies/baseline.py:BaselinePolicy.pick_handout` (oldest ready first; inherited by `OvernightScheduler`). | | | | already present, skipped | n/a |
| B11 tariff hook | `b11_tariff` | Price per kWh by local hour; default flat ₹9 (ASSUMPTION), so no effect. A hook only; no saving claimed. | Time-of-day tariffs, if Delhi ever adopts them for EV charging | none | yes | Proposed (hook) | no effect by construction |
| Lost demand (censoring fix) | `lost_demand` | Adds observable lost demand to the forecaster's history: +1 per failed visit, +1 per driver redirected away or leaving the queue, + the missing share of a partial pack. Feeds the floor and `sample_demand_scenarios`. | Stockout hours undercount demand when only completed swaps are recorded (censored demand) | LOST_FAILED, LOST_PARTIAL, LOST_REDIRECTED | yes (shop / app events, through the guarded view) | Proposed; comparison registered for Session 11 | not run |

## Verdicts (Session 10, development results, smoke seed 43)

- **B8 event-triggered replan: dropped.** No effect: Guardian already replans every
  10-minute step (`forecast.refresh_min` = 10).
- **B5 cold guard: dropped.** Raised wear 8 % even inside its own model (same-model result,
  not independently validated).
- **B1 bad-data fallback: flag stays off.** Fires too often (183 stale triggers in 7 days)
  and raised wear 15 %. Session 11: retune its trigger on tuning seeds 43-52 only, with a cap:
  it may fire on at most 2 % of station-hours.
- **B3 newsvendor floor: kept** as the protection floor inside level 4R (registered in
  `docs/acceptance_log.md`, Session 11 candidate). q* median 0.989.
- Shield, B2, B6, B11: unchanged (Proposed; on/off test per `session11_ablation_plan.md`).

## B3 after the units fix

Co is now the wear of one extra full pack for every hour until forecast demand reaches it
(capped at 12 h, the plan is revised by then), at that hour's temperature; Cu is ₹60 at an
isolated station, a third of that with an alternative in reach. Smoke (seed 43, 7 days,
N_min): q* median 0.989, P10 0.969, P90 0.992; the 0.995 cap never bound (0 of the logged
station-steps). The nearby-alternative discount never applied: at N_min only 4.5 % of
stations have another within 2 km (median nearest 3.5 km), and none of those had 3 full
packs at the same time.

So q* still sits near the cap, and that is the result, not a units artefact: losing a
driver (₹60) costs far more than an extra pack's ageing until it is used (a few rupees even
over 12 hours), so cutting stock at rush hour never pays, and Guardian's wear saving has to
come from off-peak hours (overnight and the midday lull). The ₹20 / ₹60 / ₹150 sweep with
and without the alternative discount is in `session11_ablation_plan.md`.

## Where Guardian's wear saving comes from (rush vs off-peak)

Decomposition of two existing-style smokes with the passive recorder (seed 43, 7 days,
N_min, baseline vs Guardian level 4 + nudges full; `data/brain/smoke/rec_b`, `rec_g`):
full packs held on shelves each step, weighted by the ledger's per-hour wear cost at that
hour's temperature (₹0.14 / 0.19 / 0.27 per pack-hour at 15 / 25 / 35 °C). This is the
"sitting full" part of wear only, from Guardian's own estimator, a development smoke.

- Guardian holds about a third as many full packs as the baseline (baseline / Guardian =
  3.0), at every hour.
- **About 73 % of the saving comes from off-peak hours, 27 % from rush hours.** Rush hours
  here are the network's (handouts ≥ 1.5 × the mean over active hours, the fix-1 rule):
  10:00-16:59 in this world, so the "midday lull" is not a lull in this simulator.
  Overnight (22:00-06:00) gives 35 %.
- The saving per hour is almost flat (3.3-4.7 % of the total each hour), so off-peak's
  share is close to its share of the clock (17 of 24 hours). Guardian cuts stock in rush
  hours as much as at night. B3 says a rush-hour cut does not pay, and Part 2.1 finds the
  service loss in exactly those hours. A version that holds stock through rush hours and
  saves only off-peak would keep at most about 73 % of today's saving: a ceiling, not a
  measured result.
