# Claims

Only numbers in this file may be said publicly (pitch, demo, README). Rule (Session 9,
reworded): each claim cites its runs, seeds, config commit, world (fleet ratio, compliance
mode) and whether it is **blind** or **development**. Money claims are given in INR with
low / mid / high assumptions, alongside the share of the ceiling. Never combine numbers
from different configs or experiments. Wear claims use the terminal-corrected number
(Session 9, Part 1.4). A claim whose evidence changes is updated or struck in the same
session.

## Current claims (pitchable)

None. No full configuration has passed a registered blind test against the baseline.

## Development numbers (not headline claims)

| claim | number | config commit | seeds | world | blind / dev | source |
|---|---|---|---|---|---|---|
| Level 4 full cuts wear vs today's shops (whole run) | 40.4 % (92 % of a 43.7 % unlimited-charger, not terminal-corrected ceiling) | 6a3351c | 43-47, 49-52 | over-stocked (5.0 packs per driver, 1,001 drivers, 30 stations), 100 % shop compliance | development | data/sim_v2/sa/pass2.md; acceptance log "Session A, steps 2-3" |
| Nudges at level 4: partial handouts and peak P90 wait vs nudges off | 14.97 vs 19.05 per 1k pairs; 0.2 vs 1.3 min | 6a3351c | 43-47, 49-52 | over-stocked, 100 % compliance | development | same |
| Coins vs wear saving per run (level 4 full) | INR 30k vs INR 400k (one price set, no low/high) | 6a3351c | 43-47, 49-52 | over-stocked, 100 % compliance | development | same |

Session 9 Part 1 numbers on the realistic world are in `docs/progress.md` (Session 9) and
the acceptance log; none is promoted here until a blind test passes.

## Not claimable
- Anything per month or per year (no year world yet).
- Fraud or stock-move detection (blind test not run).
- Steady-state share of ceiling (quote whole-run share only).
- Any over-stocked-world number as a headline.
- The storage-charge effect as "independently validated" (`docs/degradation_validation.md`:
  comparison not run).
