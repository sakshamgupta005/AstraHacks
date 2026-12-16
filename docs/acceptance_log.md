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
