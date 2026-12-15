# ADR-008: spare packs stay at 2

**Status:** accepted (15 Dec 2026)

## Question
After the current-hour fallback fix, partial swaps rose (seed 1042: 336 → 432). Spare 3 brought
them back to 330 on seed 1042, but that was tuned on the report seed.

## Rule agreed before the dev-seed check
Adopt spare 3 only if, on dev seed 42 (5k × 7 d, May), it also brings partial swaps back to
about the baseline at ≤ 0.5 pp of wear cut, with stranding ≤ baseline.

## Evidence (5k packs × 7 days, no ledger)

| seed | run | stranded | partial | wear cut |
|---|---|---|---|---|
| 42 (dev) | baseline | 0 | 90 | — |
| 42 (dev) | scheduler, spare 2 | 0 | 149 | 30.6 % |
| 42 (dev) | scheduler, spare 3 | 0 | 143 | 30.4 % |
| 1042 (report) | baseline | 13 | 336 | — |
| 1042 (report) | scheduler, spare 2 | 6 | 432 | 30.5 % |
| 1042 (report) | scheduler, spare 3 | 6 | 330 | 30.2 % |

## Decision
On the dev seed spare 3 does not bring partial swaps back to the baseline (143 vs 90). The
rule fails, so `scheduler.spare_packs` stays at 2. The higher partial-swap count is a known
cost of the scheduler, reported with the headline. We don't tune on seed 1042 again.
