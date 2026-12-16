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
