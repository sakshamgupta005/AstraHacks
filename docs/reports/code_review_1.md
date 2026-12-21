# Code review 1 (Session 11, Part 23): independent audit

Reviewer: separate sub-agent that had not seen this session's work. Read-only audit. No runs,
no full test suite, no file changes except this one.

**Scope read:** `src/bg/sim/v2/world.py` (whole file), `ripples.py`, `guard.py`, `shops.py`,
`src/bg/sim/v3/world.py`, `v3/transit.py`, `src/bg/sim/world.py` (step, charging, swaps,
telemetry), `src/bg/sim/policies/{base,baseline,scheduler}.py`, `src/bg/brain/{pipeline,forecast,shield}.py`,
`src/bg/brain/mpc/{planner,model}.py`, `param_space.yaml`, `scripts/{s10_report,s11_report,part1_report,frontier}.py`,
the counters in `scripts/part1_probe.py` and `scripts/sim_v2_run.py`, `tests/test_hidden_truth.py`,
the relevant keys in `config/params.yaml` and `config/sim.yaml`. I checked meta files only for
run length and which counters exist (every Session 10/11 run is 21 days).

**Verdicts:** **bug** = wrong as written. **not a bug** = checked and fine. **open** = needs a
run or a decision to settle. "Numbers" = which reported numbers it could move.

## Findings

### A. Hidden-truth wall

| id | file:line | what | numbers | verdict |
|---|---|---|---|---|
| W1 | `tests/test_hidden_truth.py:80-81` | The static scan skips everything under `src/bg/sim/`, and that includes `src/bg/sim/policies/scheduler.py`, which *is* Guardian. So the Guardian policy is never checked for hidden-attribute reads. Only the runtime guard covers it, and W2 shows that guard has holes. | None found today: a grep of Guardian code shows no hidden reads apart from W3. | **bug** (test gap) |
| W2 | `src/bg/sim/v2/guard.py:68-85` | `WorldView` blocks a fixed denylist and lets everything else through. (a) `view._w` is a real slot, so `__getattr__` never runs and you get the raw world. The same goes for `view.guardian`, `view.nudger_raw` and `view.policy._world`. (b) `__setattr__` writes straight into the world, hidden attributes included. (c) Many hidden attributes are not on the list: `will_z`, `disappoint`, `off_today`, `tow_until`, `offer_log` (holds `minutes_true`), `promise` (true minutes), `true_price()`, `_eff_price()`, `price_daily`, `closures` (unannounced ones too), `partial_diag`, `noise`, `closure_aware`, `returned_at` (includes the hidden `plugin_delay_s`, `world.py:1331`), `stations.demand_weight`. | None found today (grep of `src/bg` outside the sim). The risk is in future code, Codex's merge included. | **bug** (guard) |
| W3 | `src/bg/sim/v2/world.py:622-628`, `src/bg/sim/world.py:324-332`; used by `scheduler.py:253-260, 312, 568, 581`, `brain/pipeline.py:185`, `learn/nudge.py:262, 444, 488, 689`, `loyalty/nudges.py:149, 177` | `world.open_mask()` returns the **hidden** real-time shop state: today's unannounced closed day (`shops.closed_today`), the daily opening and closing jitter, lunch breaks, and every entry in `closures`, unannounced chaos closures included. Guardian reads it on every tick. The scheduler moves a "seen shut" station's forecast to its neighbour the moment the shop shuts. The nudge engine routes and redirects drivers away from shops that are shut right now. Drivers themselves only find out on arrival (`world.py:945-957, 1177`). None of this is a swap record, telemetry, an offer, a driver report or the registered station list. An observable proxy (no swaps or heartbeat for X minutes, a shop report) would arrive late. | Wasted trips, failed visits, redirect acceptance and pauses at closed stations, for every Guardian and nudge arm. So every service guardrail verdict (level 3 at N_min, level 2 at 1.5x) and the Session 10 nudge numbers. | **bug** |
| W4 | `world.py:1269-1292` | The Session 10 "fix 2" headroom advice runs inside the world, not behind the wall. It uses only telemetry (charge of packs on chargers), the params charge table `_htf` and the driver's pack count (segment is registered). So no truth leaks, but the wall test does not cover it. | – | **not a bug** (leak); see H1 for the modelling problem |
| W5 | `scheduler.py:139` | Guardian seeds its own random stream from `world.seed`. It only drives advisory compliance and forecast noise, it is not world truth, and the stream (9003) is not used by the world. | – | **not a bug** |
| W6 | `ledger/estimator.py:51`, `aging_truth.py:74`, `mpc/planner.py:58` | Guardian's wear model uses `ledger.estimator.*` params, which are separate from the `aging.*` truth params. The MPC return charge is the params assumption (20 %), not the v2 driver thresholds. The charge-time table uses the same charger params as the physics, which is a charger spec and acceptable. | – | **not a bug** |

### B. Units

| id | file:line | what | numbers | verdict |
|---|---|---|---|---|
| U1 | `scripts/sim_v2_run.py:210-213`, `src/bg/sim/world.py:674-675` | `partial_per_1k_pairs` = 1000 x `partial_swaps` / pair visits. The numerator counts **every partial pack**: single-pack two-wheeler partials, and both packs of a partial pair counted twice. The denominator is **pair visits only**. The name, the guardrail (+0.5 per 1,000) and ADR 011's "per 1,000 pair-swaps" all suggest partial pair visits per 1,000 pair visits. As built, the metric's scale depends on the two-wheeler/e-rickshaw mix, and a change in two-wheeler partials shows up as a "pair" number. | `d_part1k`, the partial half of the guardrail (old and new rule), `part_b` in the NI margin (`s11_report.py:84-85`), every "partial/1k" figure. | **bug** |
| U2 | `scripts/part1_probe.py:60-66` + `scripts/s10_report.py:80-85` | `failed_visits` counts a visit with **any partial pack** as failed. `row()` then charges `d_fail x FAIL_INR` **plus** `d_part x PART_INR` per partial pack. So a partial pair visit is charged INR 60 + 2 x 20 at mid prices. The docstring (lines 13-15) prices them as separate events. | Net INR/month in `claims.md` (0.50/0.70/1.09 M at N_min level 3; 1.11/1.50/2.29 M at 1.5x level 2) and the tornado's money axis. The bias goes against Guardian whenever it hands out more partials. | **bug** |
| U3 | `brain/pipeline.py:132-152` vs `world.py:1136, 1196, 1263, 1306` | The brain forecaster counts **packs** (`on_swap` runs once per pack). `_tell_lost` reports a failed visit or a redirect as amount 1.0 **per visit**, so a failed pair counts half. A driver redirected away or leaving a queue is also counted as lost at the first shop **and** as a swap where he is served, which double-counts network demand. | The `lost_demand` arms of the current batch (4R + lost_demand: the shield's floor) and the passive `rush_forecast` check (target = swaps + lost). | **bug** (pairs); double counting **open** (decision) |
| U4 | `scripts/s10_report.py:45` | `MONTH = 30/21` assumes 21-day runs. Checked: all 436 metas in `p1/main` and `s10/*`, and the s11 runs, have `days = 21`. | – | **not a bug** (use `m["days"]` to make it safe) |
| U5 | `brain/mpc/param_space.yaml` (`stockout_rupees`), `mpc/model.py:141-170` | The knob is documented as a penalty "per driver not served", but the MILP's demand and handouts are **packs**: a pair counts twice, and one full plus one partial pack scores as half served. | MPC arm behaviour at pair-heavy stations. | **open** (decide the unit) |

### C. Seeds

| id | file:line | what | numbers | verdict |
|---|---|---|---|---|
| R1 | all `default_rng((seed, k, ...))` | Every stream is a tuple key `(seed, purpose[, ent, day])`. I found no `seed + offset` arithmetic, so seed 43 day 1 can never equal seed 44 day 0. The 7600+p (CRN), 7200-7404, 9001-9301 and 7301 (shops 3-tuple vs transit 2-tuple) keys never collide. Tuning seeds 43-52 and blind seeds 400000+ give disjoint streams. | – | **not a bug** |
| R2 | `world.py:323-324` (HourlyWeather CSV), `common/weather.py:11-12` | Every seed shares the same weather path and the same city. The seeds replicate demand, drivers and shops but not weather, so the seed CIs leave out weather variability (relevant to calendar wear). | Width of the wear-cut CIs. | **open** |
| R3 | `mpc/planner.py:103` | The MPC scenario seed comes from time and station only, so it is the same in every world seed. It differs by arm only through the forecast. This is harmless (it acts like CRN across arms). | – | **not a bug** |

### D. Statistics

| id | file:line | what | numbers | verdict |
|---|---|---|---|---|
| S1 | `scripts/s10_report.py:363-372`, `frontier.py:351-356` | The "most aggressive passing level" is the max over 5 levels (s10) or 15 levels (frontier.py), each tested on the same 10 seeds with no multiplicity correction. The legacy rule alone passes an equal-to-baseline policy about 25 % of the time per level. frontier.py's rule uses means only, is unpaired and has no interval. Picking the maximum passing level is winner's-curse selection. 1.5x already shows it: level 2 passes, levels 1 and 3 fail. | "Level 3 at N_min passes" and "level 2 at 1.5x" in `claims.md` (already marked provisional). Any "best level" picked the same way under the new rule. | **bug** |
| S2 | `scripts/s11_report.py:106-115` | The registered driver-minutes rule = upper bound of d minutes <= 0.5 **and** `df.mean() <= 0`. The second part is a point condition with no interval. A policy with a true difference of 0 passes it only about 50 % of the time (more if CRN leaves many exact ties). `dm_power()` simulates only the first part, so the reported power (10/20/30 seeds) is overstated by about 2x. | Seeds-needed and power figures from `sd_dm`; any verdict under the new rule. | **bug** |
| S3 | `scripts/s11_report.py:29-43` | `power()` draws the partial and failed differences independently. They come from the same seeds and are probably correlated, so the joint pass probability is mis-estimated (the direction depends on the sign of the correlation). | "80 % needs N seeds". | **open** (estimate the correlation from the CRN pairs) |
| S4 | `scripts/s10_report.py:140`, `part1_report.py:132-137` | The "±" spreads use `np.std` with ddof = 0: about 5 % too small at n = 10 and about 18 % at n = 3. `upper()` (line 106) and `s11_report` use ddof = 1 correctly. | Displayed ± values only. | **bug** (minor) |
| S5 | `scripts/s10_report.py:102-106` | Upper bound = mean + t(0.975, n-1) · s/√n, ddof = 1, paired by seed (`pair()` matches the same seed in both roots). This is a one-sided 97.5 % bound, slightly stricter than "upper 95 %". | – | **not a bug** |
| S6 | `scripts/sim_v2_run.py:166-169`, `world.py:772-773` | `bms_soh` draws from the shared `self.rng`, the same stream as the per-tick driving speed noise (`v2/world.py:853`). If the two arms of a pair differ in the `telemetry` flag, every driver's speed noise shifts and the pairing is lost. With equal flags it stays in sync (draw sizes are fixed). | Paired SDs, if any pair mixed flags. | **open** (check flags of paired runs) |
| S7 | `scripts/s11_report.py:4-5, 140` | The docstring offers `rescore`, but the dispatch has only `aa` and `sd`, so `rescore` raises KeyError. | – | **bug** (trivial) |

### E. Terminal state and driver minutes

| id | file:line | what | numbers | verdict |
|---|---|---|---|---|
| H1 | `world.py:1269-1292, 1349-1356` | The headroom "hold" is counted twice and does not match the model. The driver is told to wait `w_min`, but: (1) nothing reserves the pack that is about to be full, so another driver can take it; (2) he goes on driving and draining (`_drive` does not look at `offer_waiting`); (3) he comes back only when his own logit fires again (`_swaps:1026-1084`), maybe at another station and maybe much later; (4) that return trip's travel goes into `travel_min` **and** `w_min` goes into `queue_min`/`hold_min`. The hold is also charged at the *estimated* `w_min`, not the time that actually passes. | Driver-minutes and partial/1k for the fix-2 arms (`partial_headroom_min > 0`; default 0). | **bug** |
| T1 | `world.py:496, 1288, 1349` | `_held_min` is charged only at the driver's next **successful** swap. Holds still open at the end of the run, or before a stranding, are dropped. Only Guardian arms create holds, so this favours Guardian. | `queue_min`/`hold_min`, so `dmin()`, in headroom arms (small). | **bug** |
| T2 | `world.py:1162-1169, 1359-1360`; `s11_report.py:93-96` | A partial at the very end of the run never gets its follow-up trip counted. `dmin()` uses `travel_min + queue_min`, not `after_partial_min`, so the metric itself is fine. Trips are instant in the model (travel and queue are bookkeeping only), so no trip is "in progress" at the end. | `after_partial_min` diagnostic only. | **not a bug** (for `dmin`) |
| T3 | `part1_report.py:63-67`, `part1_probe.py:327-332` | The terminal correction restores shelf and charger packs only (stored kWh and ready count). It ignores the charge of packs **on vehicles** at the end, which differs when Guardian hands out more partials. | Terminal-corrected wear cut; probably under 0.5 points (not measured). | **open** |
| T4 | `scripts/frontier.py:167, 216` | `wear_cut` and `saving_rupees` are the raw wear, **not** terminal-corrected, against the Session 9 rule. Only the superseded Session A rows used this script. | Superseded rows only; any reuse of frontier.py. | **bug** (low) |

### F. Common random numbers (`world.crn`)

| id | file:line | what | numbers | verdict |
|---|---|---|---|---|
| C1 | `ripples.py:161, 175, 183` | `_react` draws from one stream per day **across all stations**. Draws only happen when policy-dependent conditions hold (`bal`, `busy_full`), so one station's outcome shifts every later station's hoarding and stop draws. It is not routed through `_r`. This only applies when `scheduler.full_compliance = 0` (main case is 1). | Reactive-compliance runs (noise in paired differences). | **bug** (CRN) |
| C2 | `world.py:114-128` (`_r`) | The streams are keyed by (purpose, entity, elapsed day). When an entity draws a different number of times in a day, every later draw that day is out of step. That happens with purpose 7 (swap-now: count depends on SoC, which depends on pack quality), 1 (offers), 10 (queue serves per station), and 4 and 5 (shop commands per station). CRN then turns into independent draws for that entity for the rest of the day. Keying purpose 7 by 15-minute decision slot and purpose 10 by visit time would keep them aligned. | Paired SDs under CRN (the A/A test bounds it: L0 = baseline exactly, which only shows the identical-path case). | **open** |
| C3 | `world.py:633-642` | A shop's refusal to *start* a charge uses `shops.compliance` (the share of "wait" advice followed, which is the opposite failure) and ignores the reacting `ripple.comp`. It hits baseline and Guardian commands alike. The baseline simply retries next tick. Guardian has already popped the pack from its queue (`scheduler.py:600-606`), so the start is lost until the next refresh (10 min). Only applies when `full_compliance = 0`. | Reactive-compliance runs. | **bug** (low) |
| C4 | `v2/world.py:853`, `ripples.py:87-93` | Speed noise uses the shared `self.rng` with a fixed-size draw every tick (in sync across arms, see S6). Queue service uses `_r(10, s)` under CRN. Chaos, closed days, life events and day multipliers have their own per-day streams. | – | **not a bug** |
| C5 | `world.py:117-118` | With CRN off (all Session 10 runs), every behavioural draw shares `rng_v2`, so the paired SDs in Session 10 include policy-induced reshuffling. This is known and is why CRN was added. | Session 10 paired SDs (and so the legacy power). | **not a bug** (documented) |

### G. Other

| id | file:line | what | numbers | verdict |
|---|---|---|---|---|
| V1 | `v2/world.py:810-811`, `v3/world.py:156-164` | The v3 TomTom time-of-day factor on **driving** speed is applied in `_apply_events`, which runs only `if self.events:`. Until the first chaos event lands in `events` (about 1 day in 3, so seed-dependent), v3 drivers drive with no traffic factor, while `_travel` already uses it. | v3 absolute drain and visit timing in the early days (v3 N_min, `v3nmin*`); paired differences barely move. | **bug** |
| M1 | `brain/mpc/model.py:207-213` | HiGHS runs with a wall-clock `time_limit` and returns its best solution so far. Under CPU contention (10-worker batches) a solve can stop at a different point, so MPC runs are not reproducible and can depend on machine load. | MPC arms. | **open** (compare `mpc.solve_s_max` with `time_limit_s`; if it ever hits the limit, use a node or iteration limit instead) |

## Counts

- **bug:** 16 (W1, W2, W3, U1, U2, U3, S1, S2, S4, S7, H1, T1, T4, C1, C3, V1)
- **not a bug:** 10 (W4, W5, W6, U4, R1, R3, S5, T2, C4, C5)
- **open:** 7 (U5, R2, S3, S6, T3, C2, M1), plus the double-counting half of U3

## Bugs ranked by how much they could move reported numbers

1. **W3: hidden shop availability (`open_mask`) read by Guardian and the nudge engine.** It touches every Guardian and nudge service number, and so every guardrail verdict. Fix: give Guardian an observed status (last swap or heartbeat, shop report) with a delay. Rerun: the level 3 (N_min) and level 2 (1.5x) evidence, plus any nudge figure.
2. **S1: picking the most aggressive passing level with no multiplicity control.** The "level 3 passes" and "level 2 at 1.5x" verdicts may be selection noise. Fix: pre-register one level, or correct (Holm, or a single gatekeeping order from strict to loose), then confirm on blind seeds.
3. **U1: the partial/1k numerator counts all partial packs, the denominator only pair visits.** It changes the scale of the partial guardrail and its +0.5 limit. Fix: report partial pair visits per 1,000 pair visits and partial single packs per 1,000 single visits separately, then re-score (recomputable from `visit_log` and the counters only where those were saved, otherwise rerun).
4. **H1 and T1: the headroom hold is counted twice, not reserved, and dropped at the end.** It moves driver-minutes and partial/1k for the fix-2 arms. Fix: model the wait (driver parked at the shop, pack reserved, real time until full), charge it once, and flush open holds at the end.
5. **S2: the driver-minutes rule's mean-only failed-visit condition, and power that ignores it.** Seeds-needed is understated by about 2x, and an equal policy fails about half the time. Fix: give the failed part a NI bound too, and simulate both parts in the power.
6. **U2: partial visits charged as both a failed visit and partial packs.** Net INR/month is too low for Guardian. Fix in `row()` (no rerun: recompute from meta). All money rows in `claims.md` become superseded until recomputed.
7. **U3: lost demand in visit units against pack-unit swaps; pairs undercounted.** It moves the `lost_demand` arms of the current batch (shield floor) and the `rush_forecast` check. Fix: report `amount = k` for failed visits and redirects. Rerun the `lost_demand` arms.
8. **V1: v3 traffic factor missing before the first chaos event.** It moves the absolute v3 numbers. Fix: call the traffic update hourly whatever the events. Rerun the v3 N_min runs.
9. **C1, C3: CRN and compliance in reactive-compliance runs.** Low (main case full compliance).
10. **T4, S4, S7, W1, W2:** these change no current claim (T4 only superseded rows). W1 and W2 should be fixed before Codex's merge.

Not checked: `bg.forecast.model.FleetForecaster` and `bg.scheduler.core` internals beyond what they read from the world; `learn/nudge.py` beyond its world reads; I ran no simulations, so every "open" item still needs a run or data check.

## Resolution (Session 11, 2026-12-21, after the batch was stopped)

All fixes are in the working tree; every Guardian number before them is superseded
(claims.md, acceptance log). Baseline (today's shops) is unchanged by W1-W3: a 1-day seed 43
baseline run reproduces 77.653 wear, 2,990 swaps, 14 partials, 13 failed visits.

| id | resolution |
|---|---|
| W1 | Fixed. The static wall scan now includes `src/bg/sim/policies/`; new static test bans escape hatches (`_w`, `_o`, `nudger_raw`, `guardian`, `__getattribute__`, `__dict__`) in Guardian code. |
| W2 | Fixed. `WorldView` is a read-only whitelist (`WORLD_VISIBLE`, plus `stations`, `inventory`, `drivers` whitelists); names were recorded from real Guardian runs (scheduler levels, nudges, brain flags, MPC) and checked as observable; writes raise; no raw slot is reachable by attribute. Runtime test: 3-day Guardian runs (scheduler + nudges; brain flags; MPC) must finish without a `HiddenTruthError`. |
| W3 | Fixed. Guardian's `open_mask` is `scheduled_open_mask`: published hours minus announced closures. The world refuses a plug command at a shop that is really shut (closed day, lunch, unannounced closure), since no staff are there. |
| U1 | Fixed. `partial_per_1k_pairs` = partial pair visits per 1,000 pair visits; `partial_per_1k_visits` added (any partial visit per 1,000 visits). New metas carry `metric_defs: s11`. |
| U2 | Fixed. Money charges a partial visit once (`PART_INR` per partial visit) and `FAIL_INR` only for visits with no pack; month scaling uses the run's own days (U4 hardening). Legacy metas keep the old formula (superseded rows only). |
| U3 | Pairs: fixed (lost demand in packs). Double counting (a redirect is lost at the first shop and a swap at the next): **not a bug**: the forecaster is per station, and each shop did see that demand. |
| U5 | Decided: the MPC penalty is per pack (documented in `param_space.yaml`). |
| R2 | **Not a bug** for paired verdicts (both arms see the same weather), but the CIs are conditional on Feb-Mar 2027 weather; stated as a caveat in the claims. Seasonal worlds are the check (summer stress world). |
| S1 | Wording: every development verdict states the best-of-levels selection bias (`s11_report.CAVEAT`); only the registered blind test supports a claim. |
| S2 | Fixed. `dm_power` includes the point-estimate failed-visit cap; every verdict line prints its power. |
| S3 | Fixed inside S2: (d minutes, d failed) are drawn jointly with their observed correlation. |
| S4 | Fixed (ddof = 1 in the displayed spreads). |
| S6 | **Not a bug**: every run goes through `part1_probe.py`, which never turns `telemetry` on, so no pair mixes flags. |
| S7 | Fixed (docstring now lists only the commands that exist). |
| H1 | Fixed. A headroom hold counts once, as waiting (the driver would wait at the shop), and that return trip's travel is excluded (`held_return_min`, subtracted in the metric). The feature is off (`partial_headroom_min = 0`) in every arm planned. |
| T1 | Fixed. Holds still open at the end are counted (`settle_holds`); a hold counts when the next visit starts, whether or not it succeeds. |
| T3 | Fixed. The terminal correction includes the charge left on vehicles (`end_kwh_vehicle`). |
| T4 | `frontier.py` metrics marked legacy (raw wear); no new number uses them. |
| C1 | Fixed. Shop hoarding draws use per-station CRN streams (purposes 11, 12). |
| C2 | **Open, accepted as a limitation**: streams fall out of step within a day when an entity draws a different number of times. Not fixed: CRN gave no variance reduction (Session 11 A/A), and the paired spread of the primary metric (driver minutes) is already small. |
| C3 | Fixed. A shop's refusal uses the reacting compliance and applies only to Guardian's commands (only when `full_compliance = 0`). |
| V1 | Fixed. v3 re-applies its traffic factor every hour. |
| M1 | MPC timing now reports `time_limit_hits`; a run with 0 hits is reproducible, any MPC result with hits is flagged. |
