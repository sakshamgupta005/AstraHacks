# Claims

Only numbers in this file may be said publicly (pitch, demo, README). Rule (Session 9,
reworded): each claim cites its runs, seeds, config commit, world (fleet ratio, compliance
mode) and whether it is **blind** or **development**. Money claims are given in INR with
low / mid / high assumptions, alongside the share of the ceiling. Never combine numbers
from different configs or experiments. Wear claims use the terminal-corrected number
(Session 9, Part 1.4). A claim whose evidence changes is updated or struck in the same
session.

**Session 11 (2026-12-21): every Guardian verdict and number below, the money rows and the Session 10 level 3 and level 2 verdicts are SUPERSEDED (reason: W3 hidden-truth leak + review bugs; see code_review_1.md). Guardian read hidden shop availability. No pitchable number until calibration v4 plus a registered blind test.**

**Service guardrail (standing rule, Session 10; the Session 11 driver-minutes rule replaces it for new tests, see acceptance log):** Guardian may never be worse than
baseline on service. Only configurations that pass the paired guardrail in `CLAUDE.md`
(failed visits and partial packs per 1,000, all seeds) may appear below.

## Current claims (pitchable)

None. No full configuration has passed a registered blind test against the baseline.

## Development numbers (not headline claims)

| claim | number | config commit | seeds | world | blind / dev | source |
|---|---|---|---|---|---|---|
| Level 4 full cuts wear vs today's shops (whole run) | 40.4 % (92 % of a 43.7 % unlimited-charger, not terminal-corrected ceiling) | 6a3351c | 43-47, 49-52 | over-stocked (5.0 packs per driver, 1,001 drivers, 30 stations), 100 % shop compliance | development, **SUPERSEDED** (over-stocked world; Session 10; also W3 hidden-truth leak + review bugs; see code_review_1.md) | data/sim_v2/sa/pass2.md; acceptance log "Session A, steps 2-3" |
| Nudges at level 4: partial handouts and peak P90 wait vs nudges off | 14.97 vs 19.05 per 1k pairs; 0.2 vs 1.3 min | 6a3351c | 43-47, 49-52 | over-stocked, 100 % compliance | development, **SUPERSEDED** (over-stocked world; Session 10; also W3 hidden-truth leak + review bugs; see code_review_1.md) | same |
| Coins vs wear saving per run (level 4 full) | INR 30k vs INR 400k (one price set, no low/high) | 6a3351c | 43-47, 49-52 | over-stocked, 100 % compliance | development, **SUPERSEDED** (over-stocked world; Session 10; also W3 hidden-truth leak + review bugs; see code_review_1.md) | same |

### Session 10 (realistic world, development; all SUPERSEDED: W3 hidden-truth leak + review bugs; see code_review_1.md)

| claim | number | config commit | seeds | world | blind / dev | source |
|---|---|---|---|---|---|---|
| Level 3 cuts wear vs today's shops (whole run, terminal-corrected), passing the service guardrail (**provisional: passed the old rule, which a policy equal to baseline passes about 25 % of the time; being re-scored under the Session 11 driver-minutes rule**) | 34.8 % (94 % of the operational ceiling); net INR 0.50 M / 0.70 M / 1.09 M per month at low / mid / high pack price (development; scaled from 21 days (x 30/21); this network slice only (44 stations, 1,852 drivers); pack price assumption INR 15k / 20k / 30k; coins and service cost deducted; electricity stock difference excluded) | 8913f31 | 43-52 (all ten) | N_min reference world (ADR 025): 8,000 packs, 4.3 per driver, 1,852 drivers, 44 stations, stock by demand, 21 d, 100 % shop compliance, nudges full | development, **SUPERSEDED** (W3 hidden-truth leak + review bugs; see code_review_1.md) | acceptance log "Session 10, Part 2.2"; `scripts/s10_report.py frontier` |
| Same at 1.25x N_min (10,000 packs) | no level passes the guardrail | 8913f31 | 43-52 | as above, 10,000 packs | development, **SUPERSEDED** (W3 hidden-truth leak + review bugs; see code_review_1.md) | same |
| Same at 1.5x N_min (12,000 packs), level 2 | 45.7 % (96 % of ceiling); net INR 1.11 M / 1.50 M / 2.29 M per month (development; scaled from 21 days (x 30/21); this network slice only (44 stations, 1,852 drivers); pack price assumption INR 15k / 20k / 30k). Provisional, as level 3 above. Fragile: levels 1 and 3 fail there | 8913f31 | 43-52 | as above, 12,000 packs | development, **SUPERSEDED** (W3 hidden-truth leak + review bugs; see code_review_1.md) | same |

Level 4 at N_min (35.4 %, Session 9) fails the guardrail and is not claimable.

Session 9 Part 1 numbers on the realistic world are in `docs/progress.md` (Session 9) and
the acceptance log; none is promoted here until a blind test passes.

## Not claimable
- Anything per year (no year world yet). Per-month money only as labelled above: a 21-day run scaled by 30/21, development, this network slice only.
- Fraud or stock-move detection (blind test not run).
- Steady-state share of ceiling (quote whole-run share only).
- Any over-stocked-world number as a headline.
- The storage-charge effect as "independently validated" (`docs/degradation_validation.md`:
  comparison not run).
