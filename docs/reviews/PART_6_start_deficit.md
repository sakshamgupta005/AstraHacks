# Part 6 | Where charge starts went missing

**Development diagnostic. Retain MPC.** The largest problem was underestimating
the size of a batch. When MPC started at least five packs with the same charge
duration, the student missed 7,745 of those starts. These groups accounted for
92.6% of all missing starts. The capacity limiter removed zero required starts.

## Scope

This is a separate replay using only the registered training export for seed
702 (v4, scheduler level 4, MPC enabled, nudges off, 14 days). Reader and
student at b192085, logger cd304be. The first 30,163 records in file order fit
the existing model. The final 12,928 supplied a within-run diagnostic. This
split can divide simultaneous stations. It is neither a separate world nor a
blind comparison. No retuning, simulator run, sealed seed or new policy.

Of 127,793 training rows grouped by time to full, 117,647 had zero starts.
The model uses absolute-error loss. The imbalance is consistent with downward
pressure on the counts. This replay cannot establish that changing loss would
improve the result.

## Held-back portion of training seed 702

| MPC starts in a single duration group | Groups | MPC starts | Missing starts |
| --- | ---: | ---: | ---: |
| 0 | 52,155 | 0 | 0 |
| 1 | 294 | 294 | 4 |
| 2 | 1,651 | 3,302 | 303 |
| 3 | 166 | 498 | 63 |
| 4 | 433 | 1,732 | 251 |
| 5 or more | 1,146 | 18,559 | 7,745 |

All classes matched on 11,712 of 12,928 decisions (90.6%). Restricting this
to decisions where MPC started a pack gives 1,194 of 2,379 (50.2%). For the
remaining 10,549 idle decisions, agreement was 10,518. Repeated decisions
can include the same waiting pack.

Of 8,366 missing starts, 166 belonged to groups whose predicted count rounded
to zero. The model proposed 16,463 starts versus 24,385 from MPC. The count
reconciles as 24,385 minus 8,366 missing plus 444 extra.

## Reproduction notes

Use the registered fit export's knobs and recorded decisions. Read snapshots in
file order and split at floor(0.70 times row count). Fit MPCStudent with the
prefix. For each suffix decision, group waiting packs with _pack_classes and
use _teacher for recorded counts. Predict from _features with the fitted booster,
using one thread. For each duration define:

- Expected = the number of recorded starts in that group.
- Requested = the raw prediction rounded as in plan(), clipped to zero through
  the number of waiting packs in that group.
- Delivered = the number of IDs from plan() in that group.
- Missing = max(expected - delivered, 0).
- Capacity contribution = min(expected, requested) - min(expected, delivered).

The capacity contribution plus max(expected - requested, 0) reconciled to the
missing count. This measures imitation at fixed decision states. The effect
on later swaps, queues and wear needs a paired policy run. Keep the previously
viewed development export out of any blind evaluation.
