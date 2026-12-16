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
