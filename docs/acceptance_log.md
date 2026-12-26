# Acceptance log

Every frozen attempt gets an entry, pass or fail. Never delete entries. Report seeds used
for acceptance become "seen" afterwards and are never used for tuning.

## Attempt 1: A1 pair-aware planner + safety valve (ADR 010, 011)
- **Commit:** 8d7c7e1 (frozen before the report runs); results in e077edf.
- **Tuned on:** seeds 42 (Part A), 43-47 (follow-up). **Report seeds:** 1042, 2042, 3042,
  4042, 5042 (Delhi v2, 5k packs x 7 d, from 2027-02-01).
- **Criteria (mean over 5 seeds):** Guardian partial swaps per 1k pair-swaps <= baseline
  + 10 %; no seed above 1.5x baseline; Guardian stranded <= baseline.
- **Numbers:** partial per 1k pairs baseline 29.6, Guardian 39.5 (limit 32.6); worst seed
  1.40x; stranded baseline 62.6, Guardian 97.2; wear cut 31.6 % (30.8-32.2).
- **Result: FAIL** (partial swaps and stranding).
- **Why:** the planner still holds packs back whenever the forecast says it can; when
  arrivals run ahead of the forecast (midday, a neighbour shut) or the station is short of
  stock (seed 3042), held packs are not full in time. The valve reacts after the shortfall
  is visible, by which time a 2-3 h charge cannot catch up.

## Attempt 2: service first, only spare packs wait (ADR 012)
- **Commit:** 434bee0 (frozen before the fresh runs).
- **Tuned on:** seeds 43-52. **Report seeds (fresh):** 6042, 7042, 8042, 9042, 10042.
- **Criteria (mean over 5 seeds):** Guardian partial swaps per 1k pair-swaps <= baseline
  + 10 %; stranded <= baseline + 5 %; no seed above 1.5x baseline on either.
- **Numbers (margin +1 pair, default):** partial per 1k pairs baseline 12.29, Guardian 14.50
  (limit 13.51); stranded baseline 166.0, Guardian 148.4 (limit 174.3); worst seed 9042 at
  2.00x on partial swaps; wear cut 31.0 % (30.2-31.5).
- **Result: FAIL** (mean partial swaps, and seed 9042 above 1.5x). Stranding passes.
- **Margin sweep on the fresh set (step 6, no further iteration):**

  | margin | wear cut mean (range) | partial per 1k pairs G (baseline 12.29) | stranded G (baseline 166.0) | seed 9042 ratio |
  |---|---|---|---|---|
  | +1 | 31.0 % (30.2-31.5) | 14.50 | 148.4 | 2.00x |
  | +2 | 31.3 % (30.9-31.5) | 16.89 | 156.8 | 2.29x |
  | +3 | 31.0 % (30.7-31.3) | 15.84 | 155.4 | 2.29x |

- **Seen set 1042-5042 (seen, not used for acceptance), margin +1:** partial per 1k pairs
  baseline 29.6, Guardian 36.2; stranded 62.6 vs 93.0 (seed 3042: 235 vs 378); wear cut
  31.6 % (30.6-32.3).
- **Why:** a bigger cover did not help, so the remaining excess is not reserve size. Four of
  five fresh seeds are at or below baseline +27 %; seed 9042 alone doubles. Excess on the
  tuning seeds was "planned too late" 52 %, stock-out 31 %, pair split 17 %.

## Decision after attempt 2
Attempt 2 FAIL (one seed, 9042, at 2.0x); frozen by decision at 434bee0 with
`service_first_margin` = +1. No further planner tuning; service handled by nudges and stock
moves in Part B. Seeds 6042-10042 are now seen. Part B acceptance uses fresh seeds 11042,
12042, 13042, 14042, 15042; tuning on 43-52.

## Attempt T1: live-drain arrivals (ADR 014) - criteria registered before the fresh runs
- **Commit:** see the freeze commit below. Busy/quiet days realism fix applies to all.
- **Tuned on:** 43-52. **Fresh seeds:** 16042, 17042, 18042, 19042, 20042.
- **Criteria (mean over 5 seeds, against the frozen planner on the same seeds):**
  arrival-time error on busy days lower with live drain; partial swaps per 1k pair-swaps
  <= frozen planner; stranded <= frozen planner + 5 %; wear cut >= frozen planner - 1 point.

## Attempt T2: charging in steps, start 0.5, stop 0.3 (ADR 014) - criteria registered
- **Tuned on:** 43-52 (start 0.3 / 0.5 / 0.7 gave the same results). **Fresh seeds:**
  16042-20042.
- **Criteria (mean over 5 seeds, against the frozen planner on the same seeds):** partial
  swaps per 1k pair-swaps <= frozen planner; stranded <= frozen planner + 5 %; wear cut >=
  frozen planner - 1 point. Pauses per station-day reported.

## Results on fresh seeds 16042-20042 (frozen at 96a4799; Delhi v2 with busy days, 5k x 7 d)
| run set | wear cut, mean (range) | partial per 1k pairs | stranded |
|---|---|---|---|
| baseline | - | 6.14 (0.74-12.7) | 16.0 (6-24) |
| frozen planner | 31.3 % (30.7-32.3) | 8.35 (2.6-11.9) | 15.8 (7-22) |
| T1 live-drain arrivals | 30.9 % (30.4-31.7) | 6.02 (1.3-10.3) | 13.4 (5-18) |
| T2 stepped charging (0.5 / 0.3) | 26.9 % (26.6-27.2) | 35.4 (30.4-42.7) | 13.6 (10-20) |

- **T1: PASS.** Busy-day arrival error 129 -> 53 min (all swaps 100 -> 66); partial swaps
  6.02 <= 8.35; stranded 13.4 <= 16.6; wear cut 30.9 % >= 30.3 %. Better than the frozen
  planner on partial swaps on 4 of 5 seeds. On the tuning seeds T1 showed no gain
  (21.6 vs 21.4 per 1k, stranded 139 vs 134), so the fresh-set gain is within seed noise
  of zero-to-positive.
- **T2: FAIL.** Partial swaps 4x the frozen planner (35.4 vs 8.35) and wear cut 4.4 points
  lower; 6.9 pauses per station-day. With the cover at P90 + 1 pair, spares are rarely
  "likely needed" within one charge, so they start late; the threshold does not matter.

## Session 8 decisions
- **T1 adopted** (`scheduler.t1_live_arrivals = true`). Its service gain showed on fresh
  seeds only, so Part B's acceptance on 11042-15042 is the independent check.
- **T2 dropped** (code kept behind `scheduler.t2_start = 0`, off). Reason: the cover already
  charges every pack likely to be needed, so pausing spare packs only adds partial swaps.
- Seeds 16042-20042 are now seen.

## Long-run learning world (Session 8) - frozen before the fresh long seeds
- Tuned on long seeds 60, 61 (Delhi 5k x 90 d from 2027-02-01; 5k, not 2k: at 2k no two
  stations are within 5 km, so no redirect is possible and, with evening packs off, no
  offer is ever made). Replay grid: within-group sd 0.8, forget 0.95/day (best of 12).
- Fresh long seeds: 21042, 22042, 23042. Reported, not pass/fail (the brief sets no bar).

## Session 8, part 2: notes before the frontier
- **Procedure:** keeping grouped prior + recency frozen at 9bdd482, although individual-only
  learning tracked prices slightly better on the fresh long seeds, was the correct
  procedure: the setting was chosen on the tuning seeds before the fresh runs, and the
  difference (0.53 vs 0.59 price error) was small.
- **Bug found (affects part 1 numbers):** look-ahead answers were passed to Guardian twice
  (once by the simulator, once by the engine), so in the part-1 long-world tables every
  look-ahead offer was counted twice, its coins counted twice and the price belief updated
  twice per answer. Fixed in part 2; the part-1 long world was not re-run.
- **Long-world wear cut explained (seed 60):** see progress.md, Session 8 part 2.

## Session 8, part 2: frontier (5k x 14 d, chaos and shop realism on)
- **Floor and ceiling.** Oracle floor = charge at the last minute, unlimited chargers, perfect
  knowledge of arrivals. Ceiling wear cut 44.1 % (pass 1, seeds 43-45) and 43.6 % (pass 2,
  seeds 43-52).
- **Booking hold fixed before the result.** The first pass-1 full-system runs reserved a booked
  pair from the moment of booking (1-3 h ahead), which hid packs from walk-ins and doubled
  partial swaps (28.8 vs 12.2 /1k). A pair is now set aside only from 30 min before the booked
  time. Only the full-policy runs were redone; off and spot have no bookings and are unchanged.
- **Pass 1 (seeds 43-45, 15 levels x off/spot/full + baseline, ~70 min):** full passes at
  levels 1-5; spot passes only at 4; off fails on stranding at most levels (3-seed noise).
  The wear cut runs from 35.9 % (82 % of ceiling) at level 1 to 39.9 % (91 %) at level 15,
  while partial/1k climbs from 10 to 195. Report data/sim_v2/front1/pass1.md, figures
  docs/figures/frontier_pass1_{a,b,c}.png.
- **Pass 2 (seeds 43-52, full, levels 1-5; level 1 added after 2-5 all failed):** only
  level 1 passes: wear cut 35.3 % = 81 % of ceiling; partial 20.9 vs baseline 19.1 (limit
  21.0); stranded 335 vs 338; P90 wait 0.0 vs 0.6 min; coins ₹43k vs measured saving ₹230k
  per run; booking acceptance 0.67, no-show 0.10, 244 slots active, habit strength 0.40;
  58.5 coins per driver-day, and these did not fall from week 1 to 2 (new slots kept
  arriving). Seed 48 is an outlier world (baseline 1,958 stranded) and decides the pass:
  levels 2-5 lose on partial there.
- **Operating point: level 1** (cover_quantile 0.90, margin 1, morning floor, 2 spares,
  habits on). Report data/sim_v2/front1/pass2.md, figures docs/figures/frontier_pass2_*.png.
- **Cascades (level 1, 10 seeds):**

| event | events | mean size | mean depth |
|---|---|---|---|
| shop closure | 21 | 13.1 | 2.81 |
| demand surge | 15 | 67.6 | 1.53 |
| rain | 13 | 30.8 | 2.85 |
| power cut | 19 | 2.2 | 1.37 |
- **Frozen at eee6cd9** (operating point level 1). B5-B7 on 11042-15042 and the two-year projection not run yet: fraud planting and stock moves are written (src/bg/learn/fraud.py, stock_moves.py) but not wired into the world.

## Session A, step 1: rules fixed before any Guardian result (2026-12-18)
- **Run length:** 5k x 21 days. Steady state = after day 14 (local midnights), whole run
  also reported. The oracle floor is now computed in every run, so the ceiling and
  Guardian's cut are measured the same way, both whole-run and steady-state.
- **Normal vs stress (ADR 023):** baseline runs on seeds 43-52 (data/sim_v2/sa). Tukey fence
  (Q3 + 1.5 IQR): stranding above **40.2 per 1,000 driver-days**, or station-days starting
  below half a day of packs above **21.7 %**. Baseline stranding per 1k driver-days:
  43 10.7, 44 7.9, 45 8.5, 46 3.4, 47 10.9, **48 138.1**, 49 3.0, 50 21.4, 51 2.2, 52 32.6.
  Low-stock share 0-10 % everywhere. **Stress world: seed 48.** Normal: 43-47, 49-52.
- **Queue calibration:** handover 2.0 min mean (Battery Smart: "under two minutes";
  Shaastra: "under five"), lognormal CV 0.5; staff 2 at stations with more chargers than the
  median, 1 elsewhere. Baseline P90 wait over all visits 0.0-0.3 min, but at peak
  0.8-1.6 min network-wide and 1.5-4.7 min at the busiest station (max single wait
  5-12 min). Load is low: ~1,000 drivers over 30 stations, ~25 visits a station-day,
  against ~40 swaps a day at a real partner station, so all-day waits stay short.
- **Oracle ceiling (baselines, whole run):** 42.8-44.5 % wear cut.

## Session A, steps 2-3: frontier, oracle-check fix, operating point (2026-12-19)
- **Attempt 1 (logged, voided):** first frontier chain ran "spot" with habits on (params
  default 1), so spot equalled full. Stopped, spot fixed to `nudge.habits=0`, those runs
  deleted; baselines kept.
- **Pass 1** (seeds 43-45, levels 1-15 x off/spot/full): data/sim_v2/sa/pass1.md. Only
  level 1 passed under the original oracle check.
- **Pass 2** (seeds 43-52, levels 1-8): data/sim_v2/sa/pass2.md.
- **Oracle-check fix (before choosing a level).** The original check flagged a run as
  beating the oracle if its day 14-21 wear was below the *baseline's* day 14-21 floor. It
  fired on most runs, nudges-off included (e.g. level 4 off on 9 of 10 seeds, by 1-7 %).
  No run ever went below its *own* floor (whole run or steady state) or below the baseline
  floor over the whole run. Cause: by day 14 a policy run's packs sit at other charge
  states than the baseline's, so the baseline's steady-state floor is not a bound for it.
  New check: whole run vs baseline floor, and whole run and steady state vs the run's own
  floor (scripts/frontier.py). Pass rules otherwise unchanged. Under it no run beats the
  oracle. Consequence: steady-state "share of ceiling" can read above 100 % against the
  baseline's ceiling; whole-run share is the one to quote.
- **Operating point: level 4** (cover quantile 0.80), full habit system, per-shop cover,
  full shop compliance. Levels passing both rules: 1, 3, 4 (2 fails stranding 240 vs 235;
  5+ fail partial handouts). Normal worlds (9 seeds), level 4 full vs nudges off at the same
  level: wear cut 40.4 % vs 41.0 % whole run (92 % vs 94 % of ceiling 43.7 %), steady
  45.5 % vs 45.8 %; partial handouts 14.97 vs 19.05 per 1k (baseline 13.86); stranded 223
  vs 223 (baseline 235); peak P90 wait 0.2 vs 1.3 min, busiest station 1.7 vs 2.9 min.
  So the planner level sets the wear cut; the nudges buy service (fewer partial packs,
  shorter peaks) for about 1 point of wear. Stress world (48): stranded 3107 vs baseline
  2904 (limit 3194), partial 54 vs 29 (no partial limit under stress).
- **Level 4 full, other numbers (normal):** offers 4.5 per driver-week, booking yes 57 %,
  no-show 10 %, 241 standing slots, handoffs 3.6/day, broken reservations 6.2 per run,
  not-nearest routing 4 %, field-team station-days 127, full packs held 684 (baseline
  2,947); coins INR 30,150 vs wear saving INR 400,154 per run; coins per driver by week
  285 / 161 / 124 (INR 13.6 / 7.7 / 5.9, taper working); network shop revenue +2.6 %;
  worst shop -42 % income (points INR 20/day vs loss INR 30/day); 3.0 shops per run lose
  over 10 %, 2.8 of them structurally weak. Runs are 21 days, so "per month" is not yet
  measurable (Session B year world).
- **Reactive shops (full_compliance=0, seeds 43-45, levels 1-15, data/sim_v2/sa_react):**
  no level passes. Level 1 partial 12.3 vs limit 10.5 (baseline 9.5); level 4 16.2. Shops
  that react to instructions cost partial handouts at every level. Open for review.
- **Shared reserve at level 4 (data/sim_v2/sa_sh15, sa_sh3):** 1.5 km finds a cluster on 2
  of 10 seeds, 3 km on 9. Effect vs per-shop cover: wear -0.3 % to +0.8 %, full packs held
  -12 to +15, stranding -59 to +80 per seed. 1.5 km passes (same as without), 3 km fails
  normal stranding (241 vs 235). Kept off.
- **No run beats the oracle** (corrected check), all 48 pass 2 rows, reactive and shared.

## Session 9, Part 1 (2026-12-19): realistic fleet, N_min, terminal correction
- **Fleet fix (ADR 024)** before any Session 9 result: 2.7 packs per driver (assumption:
  270k/100k has no verified URL), stations = drivers / 42 (~40 visits per station-day).
  Level 4 (q 0.80, margin 0, morning floor, 1 spare) set in params.yaml as the interim
  setting (user decision, Part 0).
- **N_min rule as given:** smallest total inventory at which the baseline fails at most 1 %
  of arriving drivers (no full pack, or no full pair, or stranded) and no station above 3 %.
  Failed visit = a visit handing out any pack below 98 % (evening packs taken by choice
  excluded) or a stranding at the first station tried.
- **Attempt 1 (logged, voided for the per-station part):** baseline, 7 days, seeds 43-45,
  1,852 drivers, 44 stations, totals 5,000-12,000 (data/sim_v2/p1/nmin). Network failed
  visits: 5,000 31.4 %, 5,500 10.0 %, 6,000 3.9 %, 6,500 2.3 %, 7,000 1.7 %, 8,000 1.1 %,
  9,500 0.58 %, 12,000 0.45 %. No level passes the station rule: the worst stations have
  20-40 visits in 7 days (one failure = 3 %), and shelf stock was spread by demand x the
  shop's random stock level (0.5-1.6), not by demand.
- **Rule fixes (before attempt 2):** (a) stock spread by each station's demand only (shop
  stock multiplier set to 1 for the N_min search and sweep; the 5,000-pack default world
  keeps it); (b) the 3 % station test applies to stations with at least 100 visits in the
  run, and smaller stations are listed separately; (c) a level passes only if every seed
  passes.
- **Attempt 2** (stock by demand only, station test at >= 100 visits; data/sim_v2/p1/nmin2,
  7 days, seeds 43-45). Network failed visits / worst station:
  seed 43 passes from 7,500; seed 44 from 8,000; seed 45 passes at no level up to 11,000
  (network 1.24 % at 9,000, 0.99 % at 11,000; one station at 9-58 %): seed 45 has a demand
  surge of ~118 extra visits at one station plus a shop closure, which no stock spread by
  demand fixes. **N_min = 8,000 packs** (4.32 per driver, 2.35 x packs on vehicles), the
  smallest level passing on every seed without a surge; seed 45 is reported as failing.
  The 5,000-pack world (2.7 per driver) fails 31 % of baseline visits (7 days, seeds 43-45):
  in this simulator, 2.7 packs per driver cannot serve the drivers.
- **Sweep registered before running:** 1.0 / 1.1 / 1.25 / 1.5 / 2.0 x N_min = 8,000 / 8,800 /
  10,000 / 12,000 / 16,000 packs, 1,852 drivers, 44 stations, stock by demand; seeds 43-47,
  21 days, baseline and level 4 full (100 % shop compliance). Plus the 5,000-pack default
  world (shop stock levels as in the world) on seeds 43-52.
- **Results (data/sim_v2/p1/main, 21 days, level 4 full, 100 % shop compliance;
  scripts/part1_report.py).** Terminal-corrected wear cut / operational ceiling (both
  corrected) / share: 5,000 packs (10 seeds) 5.4 % / not meaningful (the oracle charges every
  handout to full, the starved baseline hands out 30 % partial packs, so its ceiling reads
  -5 %); 8,000 (1.0 x N_min, 5 seeds) 35.4 % / 37.2 % / 95 %; 8,800 38.8 / 40.1 / 97 %;
  10,000 42.5 / 43.5 / 98 %; 12,000 46.0 / 47.6 / 97 %; 16,000 48.4 / 52.5 / 92 %. Raw cuts
  are 0.1-0.8 points higher. Failed visits baseline / Guardian: 5,000 34.0 / 19.3 %; 8,000
  1.13 / 1.23 %; 8,800 0.99 / 1.02 %; 10,000 0.79 / 0.77 %; 12,000 0.62 / 0.68 %;
  16,000 0.49 / 0.56 %. Physical and operational ceilings agree within 0.1 point at N_min
  and above (charger waits 0.02 h per handout). No acceptance decision was taken in Part 1.

## Session 10, Part 0 (2026-12-20): decisions and housekeeping
- ADR 025: reference world N_min (8,000 packs), curves over 1.0/1.25/1.5x N_min, seed 45
  named stress world "surge station", seed blocks (Codex 100-999 / 50000-50099 /
  60000-69999; Claude Code blind tests from 400000).
- `AGENTS.md` edited (factual update, ADR 025): its seed line said "60000 and up are
  reserved"; now names the sealed test block 60000-69999 and Claude Code's 400000+ block.
- Independent degradation validation (Part 1.7 plan): **not run**. None of
  data/external/validation/{naumann2020,stanford_decade,lfp228ah}/ exists.

## Session 10, Part 2.1 (2026-12-20): service guardrail, PRE-REGISTERED before any run
- **Rule (new standing rule):** Guardian may never be worse than the baseline on service.
- **Test:** tuning seeds 43-52, reference world N_min (8,000 packs, 1,852 drivers, 44
  stations, stock by demand, 21 days, 100 % shop compliance). Per seed, paired difference
  d = Guardian - baseline (same seed). Upper 95 % bound = mean(d) + t(0.975, n-1) x sd(d)/sqrt(n).
  A configuration passes service only if BOTH hold:
  (1) failed visits (share of arriving drivers with no full pack/pair or stranded):
      mean(d) <= 0, or upper bound <= +0.05 percentage points;
  (2) partial packs per 1,000 pair visits: mean(d) <= 0, or upper bound <= +0.5.
  The decision uses all 10 seeds. Results are also reported without seed 45 (surge
  station) and without seed 48 (stress world), for information only.
- **Fix attempts (max 3, in this order, stop at the first pass), each logged:**
  1. Protection level: before each forecast rush window a station holds at least the P90 of
     its forecast demand through that window in full packs; Guardian only holds back
     charging above that floor. Rush hours come from Guardian's own swap history (an hour
     is a rush hour if its recent mean handouts are >= 1.5x the station's mean over hours
     with any handouts). Level 4 otherwise unchanged.
  2. Fix 1 plus partial headroom: no partial pack is handed out when a full one will be
     ready within X minutes (X tuned on 43-52).
  3. Lower aggressiveness only at stations Guardian's forecast flags as high-risk.
- The surviving wear cut is reported at 1.0x, 1.25x and 1.5x N_min (terminal-corrected).
- Pre-fix check (level 4 as committed) is run under the same test first, as attempt 0.
- **Attempt 0 (level 4 as committed, no fix; N_min, seeds 43-52, data/sim_v2/p1/main +
  s10/a): FAIL.** Failed visits b 1.20 % / G 1.27 %, d +0.064 pp [upper +0.245]; partial per
  1k pairs 12.9 / 15.9, d +2.97 [upper +6.67]. Wear cut 35.4 % (96 % of op. ceiling).
- **Attempt 1 (fix 1: rush P90 floor, scheduler.rush_protect_q=0.9; data/sim_v2/s10/g1):
  FAIL** on partial packs. Failed visits 1.20 / 1.15 %, d -0.056 pp [upper +0.103] (passes:
  mean <= 0); partial 12.9 / 13.4, d +0.43 [upper +3.58] (fails: mean > 0 and upper > 0.5).
  Wear cut 35.3 %. Information only: without seed 48 it passes (partial d -0.21), so the
  stress world decides it.
- **Attempt 2 registered (fix 2: fix 1 + partial headroom), before any result.** Mechanism:
  when a shop would hand out a pack below full and the missing full pack(s) will be ready
  within X minutes on a charger, the driver is asked to wait and comes back once (no second
  wait; then takes the best pack). Waits are counted (`headroom_waits`, minutes). X is
  chosen from {5, 10, 15} min on seeds 43-52: the smallest X that passes the guardrail; the
  three X values together are attempt 2 (pass if any passes). Waiting can raise P90 wait;
  that is reported, not part of the pass rule (rule set before results, Part 2.1).
  Amended before any 21-day result: a 3-day smoke at N_min (seed 43, X = 15) shows the
  headroom wait fires once in 3 days (partial packs go out when no charger pack is near
  full). A smaller X can only fire less, so X = 15 is run first; if it fails, 5 and 10 are
  not run and attempt 2 is a FAIL. Data: data/sim_v2/s10/g2, run names h15_g_<seed>.
  Second amendment, before any 21-day result (user note, Session 10): the first X = 15 batch
  was stopped unread and rerun with this recording.
  - Arms: the headroom wait applies to **Guardian only** (it is `scheduler.partial_headroom_min`
    on Guardian's planner; the baseline has no such setting and never holds a driver). It is
    a Guardian policy and its cost is on Guardian's side.
  - The held minutes are added to that driver's queue wait at the return visit, so they are
    in the reported wait figures (`ripples.wait_mean_min`, `wait_p90_min`, peak mean and
    P90) and in the driver's experience (a hold counts toward a "bad" visit above 5 min).
    Each hold is also listed (`v2.headroom_list`: local hour, minutes).
  - Reported next to partials per 1,000: mean and P90 wait, overall and at peak, for
    baseline, attempt 1 and attempt 2. If partials fall but peak P90 wait rises, that is
    reported as a trade, not a pass. The pass rule itself is unchanged.
  - Verdict on all seeds 43-52; "without 45/48" rows are information only.
  - If attempt 2 fails: attempt 3 exactly as registered (lower aggressiveness only at
    stations Guardian's forecast flags as high-risk); no attempt 4. If attempt 3 fails, the
    guardrail is recorded as failed at level 4 and Part 2.2 picks, per world, the most
    aggressive level that passes.
  - Diagnosis only (no tuning): at every partial handout the world records the highest
    charge among packs on chargers at that station and the minutes until it is full
    (`v2.partial_charger`), for a histogram in the report.
- **Attempt 3 registered (fix 3), before any attempt-2 result was read.** Fix 2 (rush floor
  q 0.9 + headroom X = 15) plus: at each planning refresh, a station is high-risk if its
  forecast rush-hour demand per charger (max over its rush hours of recent mean handouts,
  Guardian's own swap history, rush hours as in fix 1, divided by its registered charger
  count) is in the top 25 % of stations (`scheduler.risk_top_share` 0.25). At high-risk
  stations the cover quantile is raised from 0.80 to 0.90 (level 2's value,
  `scheduler.risk_quantile` 0.9); all others stay at level 4. Run only if attempt 2 fails.
  Same test, all seeds 43-52; data/sim_v2/s10/g3, run names r90_g_<seed>. No attempt 4.
- **Attempt 2 (fix 2, X = 15; data/sim_v2/s10/g2): FAIL** on partial packs (all seeds
  43-52). Failed visits 1.20 / 1.16 %, d -0.044 pp [upper +0.123] (passes); partial per 1k
  12.9 / 13.7, d +0.79 [upper +3.80] (fails). Wear cut 35.1 %. Waits incl. holds: Guardian
  mean 0.24 / P90 0.17 min, peak mean 0.47 / P90 1.72 min (baseline 0.39 / 1.29 / 0.84 /
  3.28); 0.7 holds a day, 12.6 min each. Information only: passes without seed 48.
  X = 5 and 10 not run (registered rule). Diagnosis: at 2,493 partial handouts the fullest
  pack on a charger was <= 15 min from full in 5 %, 15-30 min in 20 %, 30-60 min in 29 %,
  60-120 min in 43 %; nothing on charge 1 % (docs/figures/p2_partial_cause.png).

## World v3 before/after test, PRE-REGISTERED (Session 10; run only after Session 10's stop point)

- Code: `src/bg/sim/v3/` (World v3 = v2 + real station sites from the user-supplied list,
  TomTom time-of-day traffic, corridors between real transit stops, station demand from
  corridors in reach). Selected per run with `--world-version v3`; default stays v2.
- Step 0, N_min for v3: the station layout changes, so N_min is rechecked on v3 with the
  Session 9 N_min rule unchanged (seeds 43-44, demand-only stock, the station test only at
  >= 100 visits). If v3's N_min differs from 8,000, v3 runs use v3's N_min.
- Runs: v2 vs v3, baseline vs Guardian at the guardrail-passing level (from Part 2.1 / 2.2;
  if none passes at level 4, the most aggressive passing level), N_min, seeds 43-52,
  21 days, same flags as the Session 10 N_min runs (1,852 drivers, 44 stations, stock by
  demand).
- Report: terminal-corrected wear cut, failed visits, partials per 1,000, P90 wait at peak,
  each station's share of swaps (v3 also against its demand weight).
- **Pass** (the result does not depend on our guesses): |v3 wear cut - v2 wear cut| <= 5
  percentage points AND the same guardrail verdict (Part 2.1 test, all seeds 43-52).
  If it moves more, v3 becomes the reference world and every headline is restated on v3.
- **Attempt 3 (fix 3, data/sim_v2/s10/g3): FAIL** on partial packs (all seeds 43-52).
  Failed visits 1.20 / 1.14 %, d -0.064 pp [upper +0.044] (passes); partial per 1k
  12.9 / 13.3, d +0.35 [upper +2.70] (fails). Wear cut 35.0 %. Waits: Guardian peak P90
  1.73 min vs baseline 3.28; 0.7 holds a day. Information only: passes without seed 48.
- **Verdict: the guardrail FAILED at level 4** (three registered fixes, none passed). No
  attempt 4.

## Session 10, Part 2.2 money frontier, PRE-REGISTERED (before any run)
- Levels 1, 2, 3, 5 as defined in scripts/frontier.py LEVELS, nudges full, no guardrail
  fixes (the fixes were level-4 attempts and all failed); level 4 from the existing runs.
- Worlds: 8,000 (N_min), 10,000 (1.25x), 12,000 (1.5x) packs; 1,852 drivers, 44 stations,
  stock by demand, 21 days, seeds 43-52; baselines from the existing n<packs>_b runs.
- Each (level, world) gets the Part 2.1 guardrail test against baseline on all ten seeds.
  Per world the headline candidate is the most aggressive level that passes; its wear cut
  is the candidate number. If no level passes in a world, that is reported as such.
- Net INR per month as in the Session 10 brief (wear saved low/mid/high - coins - service
  cost - terminal restore; electricity stock difference excluded, footnoted).
- Data: data/sim_v2/s10/fr, run names L<level>_n<packs>_g_<seed>.
- **Machine shutdown during Part 2.2 (Session 10).** Check of every registered run:
  batch A 172/172, attempts 1-3 10/10 each, brain smokes 11/11 complete (all meta.json
  parse); frontier 20/120 complete, 100 not finished (no partial outputs: a run writes
  meta.json only at its end). The 100 are run as registered: rerun after machine shutdown,
  no config change (`scripts/run_jobs.sh` skips finished jobs).

## Session 11 candidate: level 4R "rush-hour lock", PRE-REGISTERED (Session 10; not run)
- Why (diagnosis, Session 10, development): about 73 % of level 4's wear saving is earned
  off-peak (docs/brain/rules_catalogue.md); the guardrail fails on rush-hour partial packs;
  at 72 % of partial handouts the fullest charging pack was 30+ minutes from full
  (docs/figures/p2_partial_cause.png). A new hypothesis from diagnosis, tested on new data:
  not an attempt 4 of Part 2.1.
- Rule: inside each station's forecast rush window (fix-1 definition: recent mean handouts
  >= 1.5 x the station's mean over active hours, Guardian's own swap history), Guardian
  holds exactly what the baseline would hold (no stock cut), and keeps at least one pack
  within 15 minutes of full on a charger; the protection floor in the window is brain rule
  B3 (newsvendor q*, Session 10 settings: ₹60 stockout isolated, a third with an
  alternative in reach). Outside the window level 4 is unchanged.
- Development: the Part 2.1 guardrail (failed visits d <= 0 or upper 95 % <= +0.05 pp;
  partial per 1k d <= 0 or upper <= +0.5), all tuning seeds 43-52, N_min, 21 days; also
  1.25x and 1.5x N_min reported.
- Then a blind test on seeds from 400000 up, registered here with their numbers before the
  run (same test, same worlds).
- Expected cost: at most about a quarter of level 4's wear saving (the rush-hour share).
  Reported as the terminal-corrected wear cut against baseline; no pass rule on wear.

## Session 11: demand censoring comparison, PRE-REGISTERED (Session 10; not run)
- Why: Guardian's demand history counts only completed swaps, so stockout hours undercount
  real demand. Brain flag `lost_demand` (default off) adds observable lost demand to the
  forecaster's history (and so to `sample_demand_scenarios`): +1 per failed visit, +1 per
  driver redirected away or leaving the queue, + the missing share of a partial pack
  ((full - charge out) / full, summed over the packs handed out). All are seen at the shop
  or in the app; the world tells the policy through the guarded view (wall test
  `test_lost_demand_hook_passes_the_guarded_view`).
- Arms (paired, same seed): with vs without `lost_demand`, everything else equal; for
  level 4 and for level 4R (its own registration above). Seeds 43-52, N_min, 21 days.
- Measures: (1) rush-hour forecast error: mean absolute error of the hourly P50 against
  completed swaps + lost demand, over each station's rush hours (fix-1 definition), and the
  hourly P90 band coverage in those hours; (2) partials per 1,000 pair visits for level 4
  and for 4R, with the Part 2.1 paired test (d <= 0 or upper 95 % <= +0.5) of with vs
  without; failed visits reported alongside.
- Development only (tuning seeds). A known bias, stated now: a failed visit or a redirect
  also becomes a swap at another station, so network-wide demand is counted twice for those
  drivers; the comparison is per station, where the undercount is.

## Session 11 Lane A: scenario-MPC brain, PRE-REGISTERED (Session 10; not run)
- What: brain flag `mpc` (default off, `src/bg/brain/mpc/`). Per station, every
  `forecast.refresh_min` (10 min): N demand scenarios from `sample_demand_scenarios`
  (Guardian's own forecast), a scenario MILP over 12-24 h in 15-min slots (charging starts
  of the waiting packs; chargers, charge time, packs; expected or CVaR cost of full-pack
  holding wear + a stockout/partial penalty; optional rush-hour lock at baseline stock),
  HiGHS; only the starts at slot 0 are applied; the shield (if on) checks the result.
- Development: tuning seeds 43-52, N_min, 21 days, paired against level 4 and level 4R
  (its own registration above), with the Part 2.1 service guardrail unchanged (failed
  visits d <= 0 or upper 95 % <= +0.05 pp; partials per 1k d <= 0 or upper <= +0.5; all
  seeds).
- Knobs (`src/bg/brain/mpc/param_space.yaml`: scenario count, horizon, stockout penalty,
  risk level, rush-hour lock) are tuned with Optuna or CMA-ES on tuning seeds 43-52 only;
  the search, its budget and the chosen knobs are logged here before the blind test.
- Blind: then one blind test on seeds from 400000 up, registered here with their numbers
  before the run; same test, same worlds.
- Keep rule (fixed now): the MPC becomes the brain only if it beats the best rule level
  that passes the guardrail (in the same world) by >= 2 points of terminal-corrected wear
  cut, with service no worse (it passes the same guardrail, paired, on the same seeds).
- Speed (development, not a result): about 0.3-0.7 s per station solve at 12 h with 10-20
  scenarios, 1-5 s at 24 h or 40 scenarios (one thread). If tuning picks a setting over
  about 1 s, the fix for later is a fast student model trained on this planner's own
  decisions (same inputs, so it can learn them).
- **Part 2.2 result (development, seeds 43-52, all 120 runs complete).** Rule as registered:
  per world, the most aggressive level passing the Part 2.1 guardrail on all ten seeds.
  - 8,000 packs (N_min): levels 1-3 pass, 4 and 5 fail. **Level 3: wear cut 34.8 %**
    (terminal-corrected), net INR 0.70 M / month mid (0.50 M low, 1.09 M high).
  - 10,000 packs: **no level passes** (all fail on partial packs: d partial/1k mean
    +0.66 to +4.70).
  - 12,000 packs: only level 2 passes (45.7 %, net INR 1.50 M / month mid); levels 1 and 3
    fail. Not monotone: at 1.25x and 1.5x the partial-pack verdict for levels 1-3 hinges on
    the sign of a mean near zero (upper 95 % bounds +1.3 to +4.4 everywhere, above +0.5),
    so the 1.5x pass is fragile; reported as is, not re-run.
  - Table and figure: `uv run python scripts/s10_report.py frontier`,
    docs/figures/p2_frontier.png. Net INR uses the Session 10 money terms in
    scripts/s10_report.py (electricity stock difference excluded).

## Session 10, Part 1b.3 joint check, REGISTERED (before the run)
- Why: no single knob brings baseline failed visits at 5,000 packs under 2 % (best: swaps
  per driver -50 %, 5.6 %; batch A, development). Three combinations, chosen from the
  sensitivity table before seeing any combined result:
  - J1: chargers per pack 0.7 + swaps per driver -25 % (km scale 0.75)
  - J2: chargers per pack 0.5 + swaps per driver -50 % (km scale 0.5)
  - J3: chargers per pack 0.7 + charge time -25 % (C-rate 0.6667) + swaps per driver -25 %
- Baseline only, 5,000 packs, 1,852 drivers, 44 stations, 21 days, seeds 43-52 (tuning),
  same settings as batch A's d5000 runs. Report failed visits % and P90 peak wait; "under
  2 %" is read on the 10-seed mean. Diagnosis only: no default changes.
- Data: data/sim_v2/s10/j, run names d5000_J<n>_b_<seed>.
- **Result (development, 30/30 runs):** J1 7.0 % (4.0-10.3), J2 4.2 % (2.8-7.0), J3 4.9 %
  (3.3-7.8) failed visits; **none under 2 %**. No default changed.

## Decision: chargers per stocked pack (Session 10 close)
- User decision (2026-12-20): chargers per stocked pack stays at 0.35 for now. It is
reset only when mentors give the real number; the affected checks (Part 1b sensitivity and
joint check, N_min, the guardrail and frontier) are then rerun as a new registered test.

## Session 11 (2026-12-20): registrations and clarifications, written before any Session 11 result
- **Part 0.5 A/A check, as specified:** "level 0" = Guardian (scheduler) wired in with
  `scheduler.zero_holdback` (new, default off: no holding back, no night pauses), nudges
  off, vs the existing baselines n8000_b / n10000_b, seeds 43-52, 21 d; the exact Part 2.1
  guardrail. Data data/sim_v2/s11/aa. Finding before the full run: on 1- and 3-day smokes
  (seed 43, N_min) level 0 reproduces the baseline exactly (same wear to 3 decimals, same
  swaps, partials, failed visits); the simulator is deterministic, so a policy that truly
  changes nothing has a paired difference of exactly 0.
- **Part 0.5 power (from Session 10 frontier and batch A data, development):** paired SD
  across seeds of the Guardian - baseline difference, median over levels 1-5: partials per
  1,000: 3.9 (N_min), 4.1 (1.25x), 2.6 (1.5x); failed visits: 0.18, 0.19, 0.11 points.
  Monte Carlo of the exact rule for a policy whose true difference is 0: at 10 seeds it
  passes 25 % of the time (each part passes about half the time, through "mean <= 0"). 80 %
  needs about 490 seeds at N_min, 540 at 1.25x, 230 at 1.5x (21-day runs). The sample
  size to use is a decision for the user (see Session 11 report); runs below use seeds
  43-52 and their verdicts are read only after that decision is logged here.
- **Part 2 clarification:** with `lost_demand` the brain forecaster changes, but level 4's
  decisions come from the scheduler's own forecast: level 4 with and without `lost_demand`
  decides identically. For level 4 only the forecast measure is compared; partials are
  compared for 4R. Forecast measure, both arms: hourly P50 and P90 of the brain forecaster
  (recorded at the first plan of each hour) vs completed swaps + observable lost demand
  (recorded passively in every arm), over each station's rush hours (fix-1 rule on the
  final history), days 3-21. Arms: level 4 + brain wrapper (no decision flag) vs + 
  `lost_demand`; 4R vs 4R + `lost_demand`; N_min, seeds 43-52, 21 d. "Helps" (on for later
  parts) = rush-hour MAE lower AND 4R partials per 1,000 not higher (paired mean).
- **Part 3, level 4R as built** (brain flags `rush_lock`, `shield`, `b3_newsvendor` on level
  4, nudges full): rush window = a rush hour (fix-1 rule on Guardian's own swap history)
  now or within the next 2 h (charge lead: a pack takes about 1.7 h); inside it the
  station charges like the baseline (every waiting pack, FIFO, as soon as a charger is
  free), which keeps the "at least one pack within 15 min of full on a charger" condition
  whenever a charger is free (not enforced separately); the B3 shield floor acts only
  inside the window; outside, level 4 is unchanged. Runs: N_min and 1.25x, seeds 43-52,
  21 d (data/sim_v2/s11/r).
- **Part 5 champion rule (fixed now, before any Part 3-4 result):** the champion is the
  configuration with the highest confirmed (21-day, all registered tuning seeds)
  terminal-corrected wear cut that passes the guardrail at N_min, among: the best frontier
  level (Session 10: level 3), 4R, tuned 4R, tuned MPC. If tuned MPC beats the best rule
  candidate by less than 2 points, the rule candidate is champion. If none passes, there
  is no champion and no blind test of a Guardian configuration.

## Session 11: common random numbers, then the guardrail sample-size rule (user decision)
- User decision (2026-12-20): no sample size registered yet. First check common random
  numbers (CRN). Finding: v2 drew all policy-dependent randomness (station choice, offer
  answers, booking shows and keeps, late taps, shop compliance, handover times) from shared
  streams, so one changed handout shifted every later draw. Built `world.crn` (default
  off; off reproduces earlier runs exactly, checked on a 1-day seed 43 run): each purpose
  draws from its own stream per driver or station per day (seed, purpose, entity, day).
- CRN A/A runs (registered now, before running): baseline, level 0 (`zero_holdback`,
  nudges off) and level 4 (nudges full), all with `--crn`, N_min and 1.25x, seeds 43-52,
  21 d (data/sim_v2/s11/crn). Level 0 vs baseline is the A/A as asked. Because level 0 is
  identical to baseline (paired difference 0 with or without CRN), the paired SD used for
  power is level 4 vs baseline under CRN (a policy that changes trajectories), per world.
- Rule to choose the sample size (user's, fixed now): if with CRN <= 30 seeds give >= 80 %
  power (true difference 0) at the current thresholds, use that seed count (seeds 53-72
  registered as tuning seeds if needed). If not, a non-inferiority margin: partials per
  1,000 no more than 5 % above the baseline rate (margin = 0.05 x the baseline's mean
  partials per 1,000 in that world), failed visits margin unchanged (+0.05 points); pass if
  the upper 95 % bound of the paired difference is <= the margin, for both; seed count
  chosen for 80 % power. The final rule applies to every remaining test; the Session 10
  frontier levels are re-scored under it, old verdicts kept.
- The non-CRN A/A batch (3 of 20 runs done) was stopped as superseded; the queued Part 2/3
  runs (not started) will be rebuilt under the registered rule with CRN.
- CRN A/A result (2026-12-20, development, seeds 43-52, 21 d): level 0 vs baseline is
  identical with CRN as without (paired difference 0, SD 0), so it passes trivially and
  says nothing about spread. Level 4 vs baseline under CRN: paired SD of partials per 1k
  5.93 (N_min) and 4.70 (1.25x); failed visits 0.288 and 0.209 points. These are not
  smaller than the non-CRN spreads (median over levels 1-5: 3.93 and 4.10; 0.175 and 0.191).
  Seeds for 80 % power (true difference 0): old rule 1,207 (N_min) and 752 (1.25x);
  non-inferiority margin (5 % of the baseline rate: 0.58 and 0.31 per 1k) 827 and 1,940.
  Neither branch of the registered rule gives a runnable seed count, so no sample size is
  registered yet; the question goes back to the user. A like-for-like check (level 3 with
  CRN vs the Session 10 level 3 without CRN, 20 runs) is running to show whether CRN
  helps at all.

## Session 11 note 2 (2026-12-21): rule changes, logged before use (user decision)
- **World v3 stocking fix (rule change, before any rerun).** The registered N_min recheck
  (data/sim_v2/s11/v3nmin, 7 d, seeds 43/44, 7,000-16,000 packs) found no N_min: on seed 44,
  station 41 (list row 37, New Delhi) failed 29-49 % of visits at every stock level. Cause:
  v3 spread shelf packs, and so chargers, by drivers' home stations, while arrivals follow
  v3's corridor demand. Station 41 had 1.42 % of demand but 4 packs and 2 chargers. The user
  ruled this an inconsistency inside v3, not tuning: v3 now stocks by its own corridor demand
  (`WorldV3._stock_demand`, the arrival share). At 10,000 packs, station 41 goes from
  4 packs / 2 chargers to 87 / 30. v2 is unchanged. The old v3nmin results are kept and
  marked pre-fix; the recheck and Part 1 are redone as registered, on the fixed v3
  (data/sim_v2/s11/v3nmin_fix, same grid).
- **Service rule replaced (user decision).** Both non-inferiority branches needed 750+
  seeds, and CRN did not shrink the spread, so the spread is real differences between
  worlds, not draw noise. New rule for every remaining test (CRN on):
  1. Primary metric: driver battery minutes per driver-day = travel to stations for swaps
     (every trip, including trips to a shut or empty station) + queue waiting + minutes
     held by the headroom rule, summed over all drivers and divided by drivers x days
     (equal to the per-driver mean). Extra trips caused by partial packs are real trips in
     the sim and are counted through their travel and queue minutes; the minutes of trips
     that follow a partial pack are also reported on their own (`after_partial_min`).
     Measured by new counters in world v2 (`queue_min`, `hold_min`, `after_partial_min`;
     `travel_min` existed). Return legs are not separate in the sim: the driver resumes
     from the station.
  2. Hard cap: failed visits, paired mean difference <= 0 (point estimate).
  3. Partials per 1,000 pairs: reported for every run, not a gate.
  4. Margin: +0.5 driver-minutes per driver-day (about INR 1 of a driver's time at
     INR 2/min). Pass: upper 95 % bound of the paired difference <= +0.5 min, and the
     failed-visit cap. Seed count: power is computed from the paired SD of the new metric on
     the CRN level 0, 3 and 4 runs. If 30 seeds or fewer give >= 80 % power, the smallest
     such n is used (seeds 53-72 registered as tuning seeds if more than 10 are needed); if
     30 are not enough, 30 seeds are used and the power is stated in every verdict.
  5. **Provisional:** this metric was designed after seeing Session 10's partial-pack
     results, so development verdicts under it are provisional. The registered blind test
     on fresh seeds is the real check.
  6. The Session 10 frontier levels and 4R are re-scored under it; old verdicts stay above.
- The existing CRN runs predate the new counters (they have `travel_min` but no queue or
  hold minutes), so the CRN baseline, level 0, level 3 and level 4 runs (seeds 43-52, N_min
  and 1.25x) are rerun with the counters before the paired SD is computed. The sim is
  deterministic and the counters draw no random numbers, so the reruns reproduce the same
  trajectories.
- Like-for-like CRN check (level 3, seeds 43-52, 21 d; Session 10 runs without CRN vs
  Session 11 runs with CRN): paired SD of partials per 1k 3.93 -> 5.41 (N_min) and
  4.10 -> 3.96 (1.25x); failed visits 0.164 -> 0.291 and 0.220 -> 0.204. CRN does not reduce
  the spread here. Under CRN the level 3 mean partial difference at N_min is +1.52 (no CRN:
  -0.51), so the Session 10 level 3 pass leaned on favourable draws. CRN stays on, as the
  user decided, for every remaining test.

## Session 11: review findings 1 (2026-12-21)
- claims.md / readiness.md: per-month money is now labelled as a 21-day run scaled by
  30/21 for this 44-station, 1,852-driver slice (development; pack price assumption INR
  15k/20k/30k); "not claimable" now covers per-year only; the stale "no low/mid/high price"
  line is removed. Level 3 (N_min) and level 2 (1.5x) guardrail passes are marked
  provisional: the old rule passes a policy equal to baseline ~25 % of the time.
- `s10_report.guard` is marked LEGACY (reproduces old verdicts only); new verdicts come
  only from `s11_report.dm_verdict` (driver-minutes rule).
- `PART_INR` and `FAIL_INR` added to docs/data_provenance.md as unsourced assumptions
  (tornado chart: later Part).
- `codex/nudge-routing` (7bca8ab, based on fcdf4aa): reserved/held counts come from the
  nudger's own booking records (`self.bk`), not simulator driver state. Wall test plus
  tests/learn with `BG_WALL_PATHS=src/bg/learn:scripts/learn` on the branch: 69 passed.
  Not merged yet: merging now would change nudge behaviour in the middle of the Session 11
  measurement runs (nudges full). Merge after Session 11's Parts 1-3, then the full suite
  and a paired development run before any blind test uses it.
- `codex/learning` (PR #1): not merged (old base, would delete newer work); untouched.
- CI: `.github/workflows/no-station-lists.yml` fails if anything under
  `data/external/stations/` or any `*stations*.csv` is committed.

## Session 11 note 3 (2026-12-21): after code review 1 (user decision)
- Code review 1 (docs/reports/code_review_1.md, independent sub-agent): 33 findings,
  16 bugs. W3 confirmed by reading the code: Guardian (scheduler, brain, nudge engine)
  calls `world.open_mask()`, which includes hidden shop availability (unannounced closed
  days, hour jitter, lunch, unannounced closures).
- **Superseded** (reason: W3 hidden-truth leak + review bugs; see code_review_1.md): every
  Guardian verdict and number in claims.md, the money rows, and the Session 10 level 3
  (N_min) and level 2 (1.5x) verdicts. The old verdicts stay in this log as they were.
- Plan (user): the running batch finishes (its baselines stay useful); the planned 40-run
  level 3/4 rerun is dropped. Order: W1 and W2 (close the doors), W3, the other bugs that
  change numbers (H1, T1, U1, U2, U3, V1 and any other result-affecting bug; each open item
  decided in writing), S2 (honest power incl. the point-estimate failed-visit cap, stated
  in every verdict), S1 (development verdicts state the best-of-levels selection bias; the
  final claim comes only from the registered blind test), full suite + wall test. Then
  calibration v4 on the fixed code, with one headline rerun (baseline, levels 2-4, 4R, MPC;
  v4, CRN, driver-minutes rule, seeds 43-52) reported beside the leaky Session 10 numbers.
- Source edits wait until the batch finishes, so no queued run picks up half-changed code.
- Codex's prep branch merges only after W1/W2 are closed and its code passes the stricter
  wall test; its ADRs 025/026 are renumbered to the next free numbers at merge, references
  fixed.
- Batch data/sim_v2/s11/dm (60 CRN runs: baseline, level 3, level 4 with driver-minute
  counters) **stopped after code review; superseded by W1-W3 fixes and calibration v4**
  (user, 2026-12-21). 11 runs had finished and are kept; no partial outputs. The v3 recheck
  on the fixed stocking (data/sim_v2/s11/v3nmin_fix, 12 runs) had finished before the stop.
- Fixes for code review 1 applied (W1, W2, W3, U1, U2, U3 pairs, H1, T1, T3, C1, C3, V1,
  S2, S3, S4, S7, T4 legacy note, M1 flag); open items decided in writing
  (docs/reports/code_review_1.md, "Resolution"). Baseline unchanged (1-day seed 43 check).
- **Driver-minutes power (note 2 rule), registered now, before any result on fixed code.**
  Paired SD of d driver-minutes from the 6 kept pre-fix CRN pairs (data/sim_v2/s11/dm,
  level 3 / level 4 vs baseline, seeds 43-44): differences +0.59 to +0.77 min/driver-day,
  SD under 0.1 within an arm, so the minutes part has power near 1 at 10 seeds. The
  failed-visit cap (paired mean <= 0, a point estimate) passes a policy equal to baseline
  about 50 % of the time at any seed count, so the joint power for an equal policy is about
  0.5 and does not reach 80 % at 30 seeds. Per the user's rule: **the rule is registered with
  30 seeds (43-72; seeds 53-72 registered as tuning seeds now), and every verdict states its
  power.** Note 3 named seeds 43-52 for the headline rerun; that conflict goes to the user
  before the headline runs.

## Session 11 note 4 (2026-12-21): failed-visit cap, seed count, calibration v4 registered
- **Seeds (user):** the headline rerun uses the registered 30 tuning seeds, 43-72 (note 2's
  registration wins over note 3's "43-52").
- **Failed-visit cap replaced (user decision, made after the S2 finding and before any v4
  result):** the point-estimate cap (paired mean <= 0) passes a truly equal policy about
  50 % of the time at any seed count. New cap, non-inferiority: upper 95 % bound of the
  paired failed-visit difference <= +0.15 percentage points, at 30 seeds. The driver-minutes
  margin stays +0.5 min per driver-day (not moved after seeing the leaky pairs, which were
  already above it). Pass = both upper bounds within their margins. Every verdict states the
  joint power (both parts together, observed correlation).
- **Calibration v4 (CALIBRATION_V4.md, user):** world v4 = v3 + calibration of each driver's
  swaps from physics (2 kWh packs, sourced daily km and Wh/km) and the unsourced behaviour
  knobs only (swap threshold, top-up habit), tuned on tuning seeds to a mean of 1.8-2.5
  visits per e-rickshaw driver-day with a realistic spread; two-wheeler riders at their
  sourced 3-5. No extra drivers, no demand scaling. Then N_min on v4, then the single
  headline rerun (baseline, levels 2-4, 4R, MPC at defaults; 30 seeds, CRN, driver-minutes
  rule + failed-visit NI cap), reported beside the leaky Session 10 numbers. Blind seeds
  400000-400009 re-registered on v4 before Part 5. The pasted file was cut off in its
  report section ("the hourly ..."); the report follows the parts that arrived.
- **Calibration v4 method (registered before any calibration run):** physics overlay in
  config/calibration_v4.yaml (2 kWh packs, e-rickshaw typical 80 km/day per CEEW; Wh/km
  unchanged at 55, consistent with Battery Smart's 70-75 km per swap on two 2 kWh packs).
  One unsourced knob: `swaps.threshold_shift_erickshaw_pct`. Grid {0, 10, 20, 30} points,
  baseline policy, v4, 8,000 packs, 1,852 drivers, 44 stations, stock by demand, 7 days,
  CRN on, tuning seeds 43 and 44. Target metric: visits per active e-rickshaw driver-day
  (days with at least one visit; days off excluded), mean over both seeds. Pick: the grid
  value closest to 2.15 inside [1.8, 2.5]; if none is inside, refine by 5 points between the
  two neighbours (logged). Two-wheeler visits per active day are reported against their
  sourced 3-5, not tuned. Before = v3 on the same code and seeds.
- **Part 4 registration (user, 2026-12-21, before any tuning): one objective for the brain.**
  The MPC planner and the Optuna tuning both maximise: wear INR saved (pack price mid for
  tuning; low/mid/high reported) - driver minutes x INR 2 - coins paid (INR). The tuner
  searches the nudge knobs (booking rules, priority pair, redirect thresholds, coin sizes)
  in the same search as the charging knobs, not as a separate step. The service guardrail
  (driver-minutes margin + failed-visit NI cap, 30 seeds) stays the pass/fail test; the
  objective only changes what the brain aims for. Implemented at Part 4, on world v4.
- **Calibration v4 grid result (data/sim_v2/s11/cal; v4, baseline, 8,000 packs, 7 d, seeds
  43-44, mean of two seeds):**

  | arm | e-rickshaw visits / active day (all days) | spread 0/1/2/3/4+ (driver-days) | 2W visits / active day | packs / driver-day | visits / station-day | failed visits |
  |---|---|---|---|---|---|---|
  | v3 (before) | 1.17 (0.82) | 0.30 / 0.59 / 0.11 / 0.00 / 0.00 | 1.38 | 1.65 | 38 | 0.38 % |
  | v4, shift 0 | 1.47 (1.06) | 0.28 / 0.42 / 0.27 / 0.03 / 0.00 | 1.72 | 2.29 | 53 | 0.43 % |
  | v4, shift 10 | 1.63 (1.29) | 0.21 / 0.37 / 0.34 / 0.07 / 0.01 | 1.72 | 2.56 | 58 | 0.83 % |
  | v4, shift 20 | 1.88 (1.59) | 0.15 / 0.29 / 0.41 / 0.13 / 0.02 | 1.73 | 2.93 | 66 | 1.59 % |
  | v4, shift 30 | **2.19** (1.75) | 0.20 / 0.17 / 0.38 / 0.19 / 0.06 | 1.73 | 3.40 | 76 | 3.23 % |

  Pick by the registered rule: **shift 30** (closest to 2.15 inside 1.8-2.5). Shift 30
  means e-rickshaw drivers swap at about 30 points more charge than in v3 (thresholds
  mostly 35-60 %): a strong behavioural assumption, flagged for mentors. Two-wheeler riders
  stay at 1.7 visits per active day, below their sourced 3-5: not tuned (no registered
  knob); flagged. Hourly profile (v4, shift 30): one late-morning peak at 10:00-11:00 (19 %
  and 12 % of visits) and a flat 13:00-16:00 shoulder (8-10 % per hour), not two humps: the
  midday swap-window preference (86 % of drivers, assumption) keeps second visits inside
  11:00-17:00. Failed visits at 8,000 packs rise to 3.2 %, so N_min on v4 moves up.
- **Registered before running (v4):** (1) N_min recheck on v4, same rule as before (failed
  visits <= 1 % network and <= 3 % at every station with >= 100 visits, every seed), 7 d,
  seeds 43-44, totals 10,000-20,000 packs (data/sim_v2/s11/v4nmin). (2) ADR 026 profile
  test, moved to v4 as CALIBRATION_V4.md asks: baseline, 5,000 packs (2.7 per driver), 21 d,
  CRN, seeds 43-52; arms (a) current window preference, (b) preferred_window_share 0.43 and
  window_bonus_rupees halved, (c) share 0 (data/sim_v2/s11/prof). Reported per arm: visits
  per active driver-day, busiest-hour share, failed visits (network, worst station), N_min
  criterion at 5,000. Arm (a) is also the validation of failure rates at 2.7 packs/driver.

## Session 11 note 5 (2026-12-21): three calibration changes, registered before any v4 headline run
- The v4 profile test / N_min batch (old timing, shift 30) was stopped after 10 of 42 runs
  (data/sim_v2/s11/prof: a/b/c at 5,000 packs, seeds 43-46 partly): source edits for this
  note would otherwise have reached its queued runs. The 10 finished runs are kept for
  information only (old v4 timing); N_min is rerun after these changes. My error: I edited
  code while the batch was queuing; stopping it is the clean fix.
- Changes (user): (1) **swap timing**: in v4 swaps happen when each driver's battery reaches
  his threshold; the 11:00-17:00 preference (a plug-in charging survey) applies only to
  optional top-ups (`swaps.window_topups_only`). (2) **Subscribers vs pay-per-swap**: the
  uniform shift is replaced by about 50 % subscribers (earlier swaps) and 50 % pay-per-swap
  (later swaps), per Autocar Professional's interview with Battery Smart's co-founder; two
  threshold shifts tuned so the e-rickshaw mean is 1.8-2.5 visits per active day.
  (3) **Delivery riders**: a threshold knob calibrated to their sourced 3-5 swaps a day.
  Evidence for 2-3 a day: WEF on a SUN Mobility auto driver ("twice or thrice a day"); low
  end: InsideEVs' reading of about 1 a day.
- **Method (registered before running):** v4 (new timing), baseline, 8,000 packs, 7 d, CRN,
  seeds 43-44. Grid: (subscriber, pay-per-swap) shift in {(20, 0), (30, 10), (40, 10),
  (40, 20)} x delivery shift {20, 40}; 16 runs. Pick: the e-rickshaw pair whose mean visits
  per active day is closest to 2.15 inside 1.8-2.5 (subscribers >= pay-per-swap), and the
  delivery shift whose delivery-rider mean per active day is closest to 4.0 inside 3-5. If
  no grid value is inside a band, refine once between neighbours (logged).
- **Grid 2 result (data/sim_v2/s11/cal2; v4 new timing, baseline, 8,000 packs, 7 d, seeds
  43-44):**

  | subscriber / pay-per-swap / delivery shift | e-rickshaw / active day | spread 0/1/2/3/4+ % | delivery / active day | ride-hail / active day | packs / driver-day | visits / station-day | failed |
  |---|---|---|---|---|---|---|---|
  | 20 / 0 / 20 | 1.66 | 27/34/31/7/1 | 2.46 | 1.58 | 2.64 | 61 | 0.76 % |
  | 20 / 0 / 40 | 1.66 | 27/34/31/7/1 | 3.52 | 1.58 | 2.73 | 65 | 0.75 % |
  | 30 / 10 / 20 | 1.90 | 26/26/34/12/3 | 2.46 | 1.58 | 3.02 | 69 | 1.47 % |
  | 30 / 10 / 40 | 1.91 | 26/26/34/12/3 | 3.53 | 1.58 | 3.12 | 73 | 1.60 % |
  | 40 / 10 / 20 | 2.12 | 20/23/33/16/7 | 2.46 | 1.59 | 3.35 | 76 | 2.47 % |
  | **40 / 10 / 40** | **2.12** | 20/23/33/16/7 | **3.53** | 1.58 | 3.44 | 80 | 2.58 % |
  | 40 / 20 / 20 | 2.25 | 20/18/35/18/8 | 2.46 | 1.58 | 3.54 | 80 | 3.44 % |
  | 40 / 20 / 40 | 2.25 | 20/18/35/18/8 | 3.54 | 1.59 | 3.63 | 84 | 3.67 % |

  Pick by the registered rule: **subscriber +40, pay-per-swap +10, delivery +40**.
  Ride-hail riders (no knob registered) stay at 1.6 visits per active day: flagged.
- **Hourly profile (v4, picked values, seed 43, 2 d diagnostic, visits by reason):**
  threshold swaps peak at 10:00 (just after the 08:30-10:30 rush) and again at 20:00 (just
  after the 17:30-20:00 rush). Drivers avoid stopping during the rush (the peak-stop penalty,
  an assumption) and swap right after it, so the two humps sit after the rush hours rather
  than inside them. Noon top-ups (now top-ups only) fill 11:00-16:00 (about 23 % of
  visits), and evening top-ups for an early start fall at 13:00-18:00. Network shares by
  hour: 10:00 18 %, 11:00 11 %, 14:00-15:00 10 % each, 20:00 4 %. Not changed: not
  registered. Flagged for mentors (Q3b, the hourly profile).
- Old-timing profile runs moved to data/sim_v2/s11/prof_oldtiming (information only). The
  registered N_min recheck and ADR 026 profile test (same jobs as registered above) now run
  on v4 with the note 5 changes and the grid 2 picks.
- **Code commit for v4: 7f67180** (ruff clean; full suite incl. the hidden-truth wall:
  167 passed, 2 skipped). The running v4 N_min recheck and profile test started on exactly
  this code (no source edits since they began). The headline rerun will be registered with
  this hash (or a later tested commit, logged) before it starts. Ride-hail riders at 1.6
  visits per active day stay as they are (small segment, no knob registered); flagged in
  the report. Rule from now on (user): no edits to `src/` while a batch is queuing jobs;
  code changes during runs go in a separate worktree.

## Session 12 note 1 (2026-12-21): Part A (snapshot-and-branch), registered before any use
- **Warm-up length K (rule fixed before computing).** Welch's method on baseline daily
  metrics: per seed, daily increments of truth wear, failed visits (stranded + partial
  swaps) and packs at stations at midnight (the runs record stock, not full packs: corrected
  before computing); averaged over seeds, smoothed with a
  centred 3-day moving average. K = the first day from which every smoothed metric stays
  within +/-10 % of its own mean over the last 7 days of the run, rounded up to a whole
  day, minimum 3. Input: the finished v4 baseline runs at 5,000 packs, 21 d, CRN, seeds
  43-49 (data/sim_v2/s11/prof/a_*, code 7f67180). Rechecked on the N_min world when the
  warm-up library is built (that world's runs, same rule); the larger K wins.
- **Warm-up = Guardian at level 0** (`scheduler.zero_holdback=1`): identical to the
  baseline (CRN A/A, Session 11 note), while the forecaster learns from the swap records.
  One snapshot per (seed, world) serves the baseline arm and every Guardian arm. Hand-over
  (bg.sim.branch) carries over only what Guardian observed; no extra hand-over days.
- **Screening is not evidence.** Runs that start from a snapshot are labelled "screening",
  never enter docs/claims.md, and only decide what gets a full run. Registered verdicts and
  blind tests stay full runs from day 1 on their own registered seeds.
- **K result (rule above, v4 5,000 packs, seeds 43-49): Welch K = 3 days** (the minimum;
  daily wear, failed visits and station stock are flat within +/-10 % from day 2: this world
  is saturated, 45,000 failed visits a day). Chart: docs/figures/s12_warmup_k.png.
- **Rule addition (logged before any snapshot or screening use):** K = max(Welch K,
  `forecast.habit_days` = 7). Reason: Guardian's forecaster uses a 7-day swap-log window
  for its habit signal; a 3-day hand-over would screen arms with an immature forecaster.
  So **K = 7 days** for now; rechecked at N_min (same rule, larger K wins).
- **Part A build (branch `s12-fast-experiments`, worktree; not yet merged: a batch was
  running on main).** `bg.sim.snapshot` (save/restore the whole world, RNG streams, policy,
  forecaster, nudge engine, v4 overlay); `bg.sim.branch.handover` (level-0 warm-up -> any
  Guardian arm; world-behaviour keys refused); `scripts/warmup_library.py`,
  `scripts/warmup_k.py`, `scripts/screen.py` (Optuna Hyperband, rungs 3/9/27 days, shared
  journal = asynchronous across workers), `scripts/champion_round.py`,
  `config/tuning_space.yaml`, `config/champion.yaml` (start: level 3 + full nudges).
  **Test (registered in the brief): restore + N days = uninterrupted run, exact,** on 3
  seeds (v2, Guardian + nudges + CRN) and on v4 (sites, traffic, transit): every array, RNG
  state and counter equal (tests/test_snapshot.py).
- **Two behaviour notes found while building (logged before any use):** (1)
  `ripples.ev_id` was keyed by `id(event)` (a memory address): stale after a restore and
  open to reuse after garbage collection in a normal run. Now keyed by the event's position
  in the append-only `w.events`. Runs with an id collision would change; none known.
  (2) `part1_probe.py`: `--set` now wins over `--level` arguments (before, the level won
  silently); `--level 0` = knobs only from `--set`. No registered job combines the two.
- **Champion-vs-challenger rule (fixed now):** objective = wear INR saved (terminal-
  corrected, mid price) - driver minutes x INR 2 - coins INR. Screening (from snapshots,
  seeds 43-52 only) ranks challengers; the top 3 at the last rung get full 21 d development
  runs with the champion and the baseline on the same seeds. A challenger becomes champion
  only if its paired objective vs the champion is > 0 (mean over all seeds) AND it passes the
  service guardrail vs the baseline. Every round goes to docs/champion_log.md. Choosing the
  best of several on the same seeds is biased upward: only a registered blind test counts.
- **Part B (fleet right-sizing) registered as ADR 027**, runs after the v4 blind test.
- **v4 N_min recheck result (code 7f67180; 7 d, seeds 43-44; rule: network <= 1 % and
  every station with >= 100 visits <= 3 %, every seed): no total from 10,000 to 20,000
  passes.**

  | packs | seed 43: network / worst station | seed 44: network / worst station |
  |---|---|---|
  | 10,000 | 1.48 % / 18.0 % (st 40) | 1.43 % / 19.3 % (st 42) |
  | 12,000 | 1.28 % / 5.5 % (st 40) | 1.32 % / 14.7 % (st 42) |
  | 14,000 | 1.12 % / 4.1 % (st 4) | 0.85 % / 11.2 % (st 16) |
  | 16,000 | 0.98 % / 4.4 % (st 27) | 0.71 % / 3.9 % (st 28) |
  | 18,000 | 1.05 % / 5.2 % (st 4) | 0.68 % / 2.9 % (st 28) |
  | 20,000 | 0.92 % / 5.5 % (st 4) | 0.53 % / 3.7 % (st 28) |

  The worst-station rate stops falling at about 4-5 % from 14,000 packs: small stations
  (about 55-70 visits a day, 1.5-2 % of visits; 14-23 failed visits in 7 days) that more
  packs network-wide do not fix. Cause not yet diagnosed. Headline NOT registered or run.
- **ADR 026 profile test on v4 (5,000 packs = 2.7 per driver, 21 d, seeds 43-52): the world
  collapses.** 98.7 % of visits fail in all three arms (3,404 packs sit on vehicles, 1,596
  on shelves with 557 chargers, against about 3.4 packs per driver-day of demand); failed
  drivers retry, so "visits" balloon to about 280 per station-day. The arms do not differ
  (the profile is flat at 7-8 % an hour, 08:00-18:00: retries, not swaps). Validation
  against the held-out fact fails: at Battery Smart's 2.7 packs per driver v4 cannot serve
  its own demand. The test says nothing about timing at this pack count.

## Session 11 note 6 (2026-12-21): v4 diagnosis (DIAGNOSTIC runs, not measurements)
- **Registered before running.** Harness `scripts/diag_v4.py` (wraps part1_probe; records
  charge sessions, first attempts vs retries, hourly station state, charge left at swap by
  subscriber flag). Code: 7f67180 plus the hidden `subscriber` flag on drivers (added to
  HIDDEN and HIDDEN_ATTRS) and the harness. Runs: baseline, v4, CRN, 7 d, seeds 43 and 44,
  1,852 drivers, 44 stations, stock by demand; 5,000 and 16,000 packs; arms: (base) as is,
  (H2) `stations.chargers_per_pack` 1.0 instead of 0.35 (sensitivity only; mentor question).
  8 runs in data/sim_v2/s11/diag. Nothing is tuned to pass; any fix is registered before
  use. Retry definition for the diagnosis: an attempt within 3 h after the same driver was
  stranded. Failure rate in the diagnosis = stranded first attempts / first attempts
  (partials are reported by the probe as before).
- Code read before running: H1 charging is current-limited CC with a taper above 90 %
  (0.5 C), so charge time scales with the missing charge (not a fixed time). H3: staff plug
  packs only while open (10 min rest); a session running at closing finishes overnight,
  but no new pack is plugged until opening. H4: a stranded driver may try again after
  `drivers.min_minutes_between_swaps` (10 min), and the probe counts every attempt as a
  visit, so retries inflate visits and the failure rate.
- **Third behaviour note (logged before use):** `load_sim_config()` and `load_params()` are
  cached, and `scripts/sim_v2_run.run()` edited them in place (world version, CRN, driver
  and station counts, `--set` overrides). Harmless for one run per process (every
  registered job), wrong for several runs in one process (the tests). `run()` now
  deep-copies both. Review fixes too: Windows-safe Optuna journal lock, warm-up K in the
  screening baseline cache name, `meta["restored"]`; restored runs keep world counters and
  scheduler logs cumulative from day 1 (screening diffs them; documented).
- **Diagnosis result (data/sim_v2/s11/diag; report docs/reports/v4_diagnosis.md).**
  2.7 packs/driver collapse: chargers bind (0.35 per stocked pack, unsourced): about
  5,750-6,050 charges a day possible against about 6,340 packs needed; with 1.0 chargers per
  pack, first-attempt strandings fall from 58-61 % to 12.6-20.9 % (shelf turnover 4/day then
  binds). Retries are 61-64 % of attempts at 5,000 packs (metric bug: counted as visits).
  Stuck small stations at 16,000 packs: not stock (station 4: 271 shelf packs, never < 2
  ready while open); every stranding falls at 08:04-08:28 or 14:15-14:42 (opening jitter,
  lunch closures), both candidate shops tried. H1 not a bug (charge time scales with the
  missing charge). H6: subscribers swap with a median 51-52 % left. Proposed fixes (H4
  metric, H5 wait-for-opening) are NOT applied; each is registered before use. Headline
  waits.

## Session 11 note 7 (2026-12-21): three v4 changes, registered before use (user decision)
- Housekeeping: the v4 N_min and profile results above sit under the Session 12 heading
  because both sessions appended to this log at the same time; they are Session 11 results.
  Branch `s12-fast-experiments` (e3d6dee, snapshot-and-branch) fast-forwarded into main so
  the N_min search can use snapshots (user's request).
- **(1) Stranding chains.** A stranding is counted once per driver attempt chain: a chain
  starts at a driver's first attempt after a successful swap (or run start) and ends at his
  next successful swap. Failed-visit rates, visits per station-day and N_min count chains
  (first attempts); retries are reported separately (`retry_attempts`). Definition only.
- **(2) Published hours.** Drivers know each shop's published opening hours (open, close,
  lunch break) and do not travel to a shop that is scheduled shut. If a candidate shop opens
  within 30 min, a driver whose battery allows it may wait for it (assumption, labelled in
  config/sources.yaml); the wait counts as queue time in driver minutes. Only unannounced
  closures (closed days, closure events, day-to-day opening jitter beyond the published
  time) count as wasted trips.
- **(3) Chargers per stocked pack: default 1.0** (assumption: typical swap racks charge
  every slot; station photos; mentor question). 0.35 is kept as a sensitivity arm for the
  tornado chart. This replaces the Session 10 decision "keep 0.35 until mentors answer"
  (user's decision now, before any 1.0 result).
- Subscriber threshold +40 stays pending mentor Q3 and is added to the tornado as a
  sensitivity.
- Then: full suite + wall, commit, push; v4 N_min recheck at 1.0 chargers per pack (same
  rule: network <= 1 % and every station with >= 100 first attempts <= 3 %, every seed;
  snapshots bracket, full 7-day runs from day 1 confirm, seeds 43-44); rerun the 2.7-packs
  plausibility check (5,000 packs, 7 d, seeds 43-44). Headline registered after, citing the
  commit, and sent to the user before starting.
- **Merged to main** (Part A + the three fixes), after rebasing onto f5d26c4: ruff clean,
  full suite incl. the hidden-truth wall 172 passed, 2 skipped.
- **Reproducibility check (user, 2026-12-21; diagnostic):** reran the finished v4 baselines
  `diag/base_5000_43` and `diag/base_16000_43` (7 d, CRN, stock by demand) on the merged
  code (data/repro). Every one of 193 meta fields and the whole diag.json are identical
  (truth wear 150.081 / 1,059.761; failed visits 233,519 / 244); the only new field is
  `restored`. So the `ripples.ev_id` fix did not touch these baselines; no earlier
  baseline result is flagged. (Guardian numbers are superseded anyway.)
- **Note 7 committed and pushed: 3f0f7eb** (ruff clean; full suite incl. wall and
  test_snapshot: 172 passed, 2 skipped). Session 12 committed 459e29d on main in the same
  checkout meanwhile (it carries my note 7 registration text); both are in 3f0f7eb.
- **N_min at 1.0 chargers per pack (registered before running; code 3f0f7eb).** Snapshots
  cannot speed this search up: each pack total is a different world, so there is no shared
  warm-up to branch from (snapshots share a warm-up across arms of one world), and the
  existing snapshots predate note 7. So the bracket is full 7-day runs from day 1: totals
  6,000-14,000 in steps of 1,000, seeds 43-44, baseline, v4, CRN (data/sim_v2/s11/nmin7).
  N_min = the smallest total that passes on both seeds (network <= 1 % and every station
  with >= 100 first attempts <= 3 %, chains), provided every larger total in the grid also
  passes; otherwise the smallest total above which all pass. 2.7-packs plausibility check:
  5,000 packs, same settings (2 runs). Reported: failed visits (chains), retries, wasted
  trips, waits for opening, visits per active driver-day.
- **N_min at 1.0 chargers per pack, result (code 3f0f7eb; data/sim_v2/s11/nmin7):**

  | packs | seed 43: network / worst station (first attempts) | seed 44: network / worst station | verdict |
  |---|---|---|---|
  | 5,000 | 51.2 % / 86.0 % (st 30, 2,551) | 68.7 % / 93.1 % (st 7, 1,501) | fail |
  | 6,000 | 6.59 % / 30.4 % (st 9, 645) | 8.87 % / 47.1 % (st 42, 325) | fail |
  | 7,000 | 2.11 % / 15.0 % (st 9, 648) | 2.92 % / 36.9 % (st 42, 314) | fail |
  | 8,000 | 1.29 % / 7.5 % (st 40, 295) | 1.58 % / 20.7 % (st 42, 319) | fail |
  | 9,000 | 1.21 % / 5.4 % (st 40, 315) | 1.11 % / 11.4 % (st 42, 316) | fail |
  | 10,000 | 0.90 % / 2.9 % (st 27, 514) | 0.79 % / 7.3 % (st 42, 302) | fail |
  | 11,000 | 0.90 % / 3.1 % (st 4, 385) | 0.78 % / 13.2 % (st 16, 333) | fail |
  | 12,000 | 0.86 % / 3.2 % (st 27, 476) | 0.71 % / 6.9 % (st 16, 335) | fail |
  | 13,000 | 0.86 % / 4.9 % (st 36, 364) | 0.55 % / 3.3 % (st 28, 367) | fail |
  | 14,000 | 0.85 % / 2.7 % (st 27, 484) | 0.46 % / 2.4 % (st 28, 376) | **pass** |

  **N_min = 14,000 packs (7.6 per driver) by the registered rule**, at the top of the grid
  (no larger total was registered, so "every larger total passes" is untested beyond it).
  The network rule alone passes from 10,000; the per-station rule (3 % of about 300-500
  first attempts in 7 days, i.e. 9-15 failures) decides. Retries: 100-240 per run (6,000+
  packs). Wasted trips (unannounced closures): 470-970 per run. Waits for opening: 0
  (drivers already decide only when shops are published open; the arrival check skips the
  rest). E-rickshaw visits per active day 2.10-2.17 (6,000+ packs).
- **2.7-packs plausibility check (5,000 packs, 1.0 chargers per pack): fails.** 51 % / 69 %
  of attempt chains fail, mostly partial packs (12,781 / 17,947 partial visits in 7 days):
  shelves rarely hold a full pack. Strandings alone were 12.6-20.9 % of first attempts in
  the note 6 diagnostic at the same setting. v4 needs about 2.8 times the reported ratio to
  meet the service rule; the remaining levers are the two mentor questions (chargers per
  pack, subscriber +40) and the unverified 2.7 itself.

- **Headline registration (DRAFT, sent to the user; not started until the user approves).**
  - World v4 = v3 + calibration (config/calibration_v4.yaml) at **code 3f0f7eb**; 14,000
    packs (N_min), 1,852 drivers, 44 stations, stock by demand, chargers per pack 1.0, CRN
    on, 21 days, full runs from day 1 (no snapshots). Seeds **43-72** (30).
  - Arms (6 x 30 = 180 runs): (1) baseline `--policy baseline`; (2) level 2, (3) level 3,
    (4) level 4: `--policy scheduler --level N --nudges full`; (5) level 4R: brain flags
    `rush_lock,shield,b3_newsvendor` on level 4 nudges full; (6) MPC at defaults: brain flag
    `mpc` on level 4 nudges full.
  - Verdict per arm vs baseline, paired by seed: PASS only if the upper 95 % bound of the
    driver-minutes difference <= +0.5 min per driver-day AND the upper 95 % bound of the
    failed-visit difference (attempt chains, pp) <= +0.15. Joint power stated with each
    verdict; S1 caveat (development, tuning seeds). Secondary: partial packs per 1,000 pair
    visits, retries, wasted trips. Wear cut terminal-corrected, whole-run share of ceiling.
  - Reported beside the leaky Session 10 numbers (labelled with their world), as the cost of
    the leak plus the recalibration. Logged as world v4. Nothing enters docs/claims.md.
  - v4 tornado (run after the headline, level 4 vs baseline, seeds 43-45): chargers per pack
    0.35 vs 1.0 (centre); subscriber threshold shift +10 (no subscriber effect) vs +40
    (centre, pending mentor Q3); PART_INR and FAIL_INR low/high; pack price low/high.
  - Expected run time: about 8-10 h at 10 workers (14,000-pack worlds; MPC slowest).
    Machine kept awake.

## Session 12 note 2 (2026-12-26): Part 2c v4 warm-up library (registered before running)
- **Rules reconciliation (10-seed vs 30-seed) & headline approval status:**
  - **10 seeds (43-52):** warm-up library and snapshot-based screening only (ADR 025,
    `docs/progress.md`, S12 note 1). Screening never enters `docs/claims.md`.
  - **30 seeds (43-72):** registered headline rerun and guardrail verdicts (Session 11
    note 4, user decision: overrides note 3's "43-52"; driver-minutes upper 95 % bound
    <= +0.5 min/driver-day AND failed-visit upper 95 % bound <= +0.15 pp, joint power
    stated). `CLAUDE.md`, `AGENTS.md`, and ADR 025 still say 43-52 and are stale on this
    point.
  - **Headline approval:** **NO (still DRAFT)** above; NOT started.
- **Registered warm-up library build (code `3f0f7eb` + `.meta.json` sidecar in
  `scripts/warmup_library.py`; no `src/` changes):**
  - Command: `uv run python scripts/warmup_library.py --days 7 --batteries 14000 17500 --seeds 43 44 45 46 47 48 49 50 51 52 --jobs 10`
  - World: v4 (`config/calibration_v4.yaml`, note 7 defaults: 2 kWh packs,
    `chargers_per_pack = 1.0`, published hours on arrival + 30 min wait), CRN on, stock by
    demand, 1,852 drivers, 44 stations, start 2027-02-01, Guardian level 0
    (`scheduler.zero_holdback=1`). 20 snapshots in `data/snapshots/v4_n{packs}_s{seed}_k7.pkl`
    plus `.meta.json` sidecars for the daily K check.
  - Pre-check of K on existing `data/sim_v2/s11/nmin7/b_14000_{43,44}` (7 d, 6 daily
    increments): Welch K = 5 days (small-count variation in failed visits: 16.3-20.3/day),
    so `K = max(Welch K, forecast.habit_days=7) = 7` days. Caveat: a 7-day run has only 6
    increments, so it overlaps the 7-day trailing window; full 10-seed check follows after
    the build, and K should be rechecked once 21-day v4 baseline runs at N_min exist.
  - Runtime estimate (from `nmin7`: `b_14000_43` 359 s, `b_14000_44` 259 s at 10 workers;
    17.5k ~20-25 % longer): ~15-25 min total in 2 waves of 10 workers. Machine kept awake
    via `SetThreadExecutionState`; no other heavy batch running.
- **Warm-up library result (code `3f0f7eb` + `.meta.json` sidecar in `scripts/warmup_library.py`):**
  - **20 / 20 snapshots built cleanly** in **917.3 s** (15.3 min wall, 10 workers; 242 MB total,
    11.44-13.03 MB per `.pkl` + 20 `.meta.json` sidecars in `data/snapshots/`).
  - Wall time per seed: 14,000 packs 353.6 / 365.0 / 377.0 s (min/med/max); 17,500 packs
    492.3 / 513.3 / 523.9 s. All runs verified `world_version=v4`, `crn=True`, `drivers=1852`,
    `stations=44`. Keep-awake caveat: the inline `0x80000001` cast failed in PS 5.1; a separate
    daemon engaged `SetThreadExecutionState([uint32]'0x80000001')` immediately and was stopped
    after completion.
  - **10-seed K check (`warmup_k` rule, 6 daily increments from 7-day runs; seeds 43-52):**
    - `14,000` packs: `wear` smooth `[132.68..135.79]` flat (`first=0`); `stock` constant
      `10566.3` (`first=0`); **`failed` raw `[18.3, 35.2, 41.2, 34.3, 35.8, 40.3]`, smooth
      `[26.75, 31.57, 36.9, 37.1, 36.8, 38.05]`, 6-day mean `34.53` -> `Welch_K = UNSETTLED`**
      (day 2 low pulls the 6-day reference down, so day 7 sits just above +10 %, 38.05 vs 37.98).
    - `17,500` packs: `wear` smooth `[166.97..170.65]` flat (`first=0`); `stock` constant
      `14066.3` (`first=0`); **`failed` raw `[16.7, 33.8, 36.1, 35.1, 40.1, 40.8]`, smooth
      `[25.25, 28.87, 35.0, 37.1, 38.67, 40.45]`, 6-day mean `34.22` -> `Welch_K = UNSETTLED`**
      (mild upward climb continues through days 6-7).
    - Conclusion: `K = 7` snapshots are usable for **screening** (not claims), with `fc.days = 7`,
      but the Welch check cannot prove `failed` has settled from a 7-day run alone. Recheck `K`
      once 21-day v4 baseline runs exist (e.g. from the headline run once approved).
  - **Readiness check (`restore` + `handover` + 1 step on `s43` for both sizes):** passed.
    `chargers_per_pack=1.0` (`10,596` / `14,096` chargers), `battery.nominal_kwh=2.0`,
    `zero_holdback=True` -> `False` after handover, `fc.days=7`, `fc_same=True`,
    `step(30.0)` advances to `2027-02-08T00:00:30+00:00`.
- **Codex branch review (read-only, no merge):** `origin/codex/nudge-routing` (`71a7e2c`) and
  `origin/codex/redirect-calibration` (`ff44a12`), base `fcdf4aa`. Overlap conflicts in
  `docs/progress.md`, `docs/readiness.md`, `src/bg/learn/nudge.py`. Findings logged in
  `docs/reports/PART_2C_WARMUP_REPORT.md` (notably: `getattr(world, "traffic", None)` silently
  swallows `HiddenTruthError` on `main`; `day_sw` lambda vs `_zero_pair`; v4 `visit_done()` and
  ±2 h `slots.get` conflict; `e62209f` and `ff44a12` are conflict-free).
- **Codex `PART_2C_review.md` fixes (`origin/codex/reviews`) & screening round 1 prerequisite check (2026-12-26):**
  - Fixed `scripts/warmup_k.py` (`pick_k` returns `None` instead of raising `StopIteration`; CLI
    prints `K = UNSETTLED` and omits `axvline` when `k is None`).
  - Fixed `scripts/warmup_library.py` (`meta_path_for`, `is_ready` checks both `.pkl` and
    valid `.meta.json` matching `world`, `world_version`, `policy`, `crn`, `batteries`, `seed`,
    `drivers`, `stations`, `days`; parent exits `1` if any worker fails). All 20 existing
    snapshots pass `is_ready` (`20 / 20`, preserved untouched).
  - Regression tests added in `tests/test_warmup_tools.py`.
  - **Screening round 1 prerequisites — NOT MET (not registered/started):**
    1. `K` is **UNSETTLED** at both `14,000` (`38.05` vs `37.981` +10% limit) and `17,500`
       (`40.45` vs `37.644`) because only 6 daily increments exist from the 7-day warm-up
       runs; the registered 7-increment trailing window (`S12 note 1`) needs longer (>= 14-21 d)
       v4 baseline runs before `K` can be called settled.
    2. `N_min = 14,000` remains at the top of the tested `6,000-14,000` bracket (larger totals
       untested).
    3. `optuna` is in dependency group `tune` (`uv run --group tune`), not the default env
       (verified available offline; `champion_params()` matches `config/tuning_space.yaml`).
    4. No concrete round-1 study config (packs, seeds, trial count, workers) has been fixed yet.
    - `df70b9d` kept separate (not merged into `main`). 180-run headline DRAFT remains pending
      user approval.
