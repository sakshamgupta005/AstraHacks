# Session 10 report: Battery Guardian

Every number here is **development** (tuning seeds 43-52) unless marked blind; none is. No
full configuration has passed a registered blind test yet.

## In plain words
- **Service guardrail.** New standing rule: Guardian may never be worse than baseline on
  service. Level 4, the Session 9 operating point, fails it at N_min (8,000 packs): slightly
  more partial packs than baseline. Three registered fix attempts all failed, mostly
  because of the stress world (seed 48). Level 4 is retired as a candidate.
- **What survives** (development): at N_min, **level 3 passes, with a 34.8 % wear cut**
  (terminal-corrected, 94 % of the operational ceiling) and net INR 0.70 M per month at the
  mid pack price (0.50 M low, 1.09 M high). At 1.25x N_min no level passes. At 1.5x only
  level 2 passes (45.7 %), and that verdict is fragile.
- **Why 2.7 packs per driver breaks.** On average a 5,000-pack network has enough stock and
  enough chargers (Little's law). It fails at the busy hours: charger capacity and the
  drivers' swap rate are the big levers. Spreading demand evenly does not help, so it is not
  about local hot spots.
- **What moves the wear cut.** By far the biggest unknown is how long packs sit at 90 %+
  today (6.2 points of swing). Swaps per driver, chargers per pack, temperature and nudge
  compliance each move it by under 2 points. Pack price moves only the money.
- **Summer.** May weather (real Open-Meteo data) gives the same wear cut as Feb-Mar
  (35.8 % vs 35.4 %, level 4).
- **Surge station** (seed 45): Guardian at level 4 is a little worse than baseline there,
  as everywhere at level 4 (failed visits 1.35 % vs 1.21 % at N_min).
- **Shops** at level 3, N_min: the median shop gains 2.7 % swap income; the worst loses
  14.3 % on average (one shop loses more than 10 %). Session A's worst case was 42 %.

## Part 0: decisions
- ADR 025 (`docs/decisions/025-reference-world.md`): the reference world is N_min (8,000
  packs, 4.3 per driver). Headline results are also shown at 1.0x, 1.25x and 1.5x N_min.
  2.7 packs per driver stays an unverified assumption (diagnostic world only). Seed 45 is
  the named stress world "surge station".
- Seed blocks: Claude Code tuning 43-52; already used blind 16042-20042; Codex train
  100-999, validation 50000-50099, sealed test 60000-69999; future Claude Code blind tests
  from 400000.
- Backlog: the learning items moved to Codex (`docs/progress.md`, "Backlog ownership").
- Independent validation: **not run.** None of the three validation folders under
  `data/external/validation/` exists.
- Mentor questions added: swaps per driver per day; chargers per station vs packs on the
  shelf; share of drivers leaving without a full pack, or waiting more than 5 minutes.

## Part 1b: why 2.7 packs per driver breaks (diagnosis)

**Little's law** (the simulator's own settings; demand from the N_min baseline, which
serves 99 % of visits):
1. Packs handed out: 66,869 in 21 days, so 3,184 a day, or **133 an hour** on average.
2. At 5,000 packs, 3,404 are on vehicles, so **1,596 are off-vehicle**.
3. Little's law: off-vehicle packs = rate x time off-vehicle, so each pack may spend on
   average 1,596 / 133 = **12 h** off a vehicle.
4. A pack needs about **1.7 h** to charge (20 % to 98 % at 0.5 C, tapering above 90 %).
5. 563 chargers (0.35 per pack) can finish 563 / 1.7 = **330 packs an hour**, 2.5x the
   average demand.
6. So on average, **Little's law does not predict that 5,000 is too few**: there is stock
   and charger capacity to spare.
7. The shortage must come from timing: demand at the busy hours (if peak demand is 2.5x the
   average, the chargers are fully used), and each of 44 stations needing its own buffer.
   The inputs that drive it are the swap rate per driver (sets demand) and chargers per pack
   (sets capacity at the peak). The sensitivity runs agree.

**One knob at a time** (5,000 packs, baseline, seeds 43-52, 21 days, development):

| knob | failed visits % (mean, range) | partial per 1k pairs | P90 wait at peak (min) |
|---|---|---|---|
| current (0.35 chargers per pack) | 34.0 (23.6-47.9) | 660 | 4.0 |
| chargers per pack 0.5 | 18.9 (12.7-26.8) | 363 | 3.7 |
| chargers per pack 0.7 | 13.0 (8.6-18.9) | 242 | 3.5 |
| chargers per pack 1.0 | 11.7 (7.7-17.4) | 213 | 3.4 |
| swaps per driver -25 % | 14.2 (8.0-22.0) | 266 | 2.5 |
| swaps per driver -50 % | 5.6 (3.9-10.0) | 89 | 0.6 |
| charge time -25 % | 17.6 (11.8-25.2) | 333 | 3.7 |
| demand spread evenly | 39.5 (25.4-71.5) | 733 | 3.9 |
| nightly truck (10 % of shelf) | 30.0 (16.4-40.6) | 590 | 4.0 |

No single knob brings failures under 2 %.

**Joint check** (three combinations registered before the run; same world and seeds):

| combination | failed visits % (mean, range) | partial per 1k pairs | P90 wait at peak (min) | inputs changed (label) |
|---|---|---|---|---|
| J1: chargers per pack 0.7 + swaps per driver -25 % | 7.0 (4.0-10.3) | 119 | 2.3 | chargers per pack (assumption), driver km per day (assumption) |
| J2: chargers per pack 0.5 + swaps per driver -50 % | 4.2 (2.8-7.0) | 63 | 0.6 | same two (assumption) |
| J3: chargers per pack 0.7 + charge time -25 % + swaps -25 % | 4.9 (3.3-7.8) | 75 | 2.3 | + charge rate (assumption) |

**None brings failures under 2 %.** A 2.7-per-driver network would need about half the
swaps per driver *and* more chargers, or something the simulator does not model, to serve
drivers as well as Battery Smart appears to. None of these inputs is sourced; all three are
mentor questions (charge time added this session).

**Tornado** (N_min, level 4 full, seeds 43-45, development; `docs/figures/p1b_tornado.png`).
Centre: wear cut 35.3 %, net INR 681k per month (mid).

| assumption (low / high) | wear cut low / high | swing (points) |
|---|---|---|
| hours at 90 %+ today (plug-in 6 h / 0 min) | 29.4 % / 35.6 % | 6.2 |
| chargers per pack (0.25 / 0.5) | 35.9 % / 34.0 % | 1.9 |
| swaps per driver (-25 % / +25 %) | 35.7 % / 34.1 % | 1.6 |
| temperature (-5 / +5 C) | 34.7 % / 35.5 % | 0.8 |
| nudge compliance (price x2 / x0.5) | 35.7 % / 35.3 % | 0.4 |
| pack price (INR 15k / 30k) | 35.3 % / 35.3 % (net INR 490k / 1,064k) | 0.0 |

No default is changed. Proposed ADR, **a question for the user**: chargers per stocked
pack (0.35) is unsourced, and it is the biggest lever on baseline failures at 5,000 packs.
Should it be re-set once mentors answer the chargers-per-station question?

**User decision (2026-12-20):** chargers per stocked pack stays at 0.35 for now. It is
reset only when mentors give the real number; the affected checks (Part 1b sensitivity and
joint check, N_min, the guardrail and frontier) are then rerun as a new registered test.

## Part 1c: stress worlds
- **Summer** (real Open-Meteo hourly temperatures for Delhi, bundled in
  `config/weather/delhi.csv`; 21 days from 1 May, not May-June). Level 4, N_min, 10 seeds:

| case | wear cut (corr.) | operational ceiling | failed visits b / G (%) | partial per 1k b / G |
|---|---|---|---|---|
| Feb-Mar (start 1 Feb) | 35.4 % | 37.0 % | 1.20 / 1.27 | 12.9 / 15.9 |
| May (start 1 May) | 35.8 % | 37.2 % | 0.82 / 0.79 | 9.1 / 9.4 |

- **Surge station** (seed 45), level 4:

| case | wear cut (corr.) | failed visits b / G (%) | partial per 1k b / G |
|---|---|---|---|
| seed 45, 8,000 packs | 34.9 % | 1.21 / 1.35 | 16.5 / 19.0 |
| other seeds, 8,000 packs | 35.4 % | 1.20 / 1.26 | 12.5 / 15.6 |
| seed 45, 10,000 packs | 41.9 % | 0.74 / 0.77 | 6.7 / 8.3 |
| other seeds, 10,000 packs | 42.5 % | 0.80 / 0.90 | 5.6 / 10.1 |

  Guardian makes the surge station slightly worse, by about the same margin as the other
  seeds: it is level 4's general service cost, not a special failure.

## Part 2: service guardrail and money frontier
**2.1 Guardrail at level 4, N_min** (all ten seeds; rule in `CLAUDE.md`):

| attempt | change | failed visits d [upper 95 %] | partial per 1k d [upper 95 %] | wear cut | result |
|---|---|---|---|---|---|
| 0 | none | +0.07 | +3.0 | 35.4 % | fail |
| 1 | rush-window floor | -0.056 | +0.43 [+3.58] | 35.3 % | fail |
| 2 | + partial headroom, X = 15 min (wait counted as service cost) | -0.044 | +0.79 [+3.80] | 35.1 % | fail |
| 3 | per-station risk level | -0.064 [+0.044] | +0.35 [+2.70] | 35.0 % | fail |

All attempts pass without seed 48. Diagnosis (attempt 2 runs, 2,493 partial handouts):
when a partial pack was handed out, the fullest pack on charge was more than 30 minutes
from full 72 % of the time, so waiting a few minutes cannot fix it
(`docs/figures/p2_partial_cause.png`). Verdict: **the guardrail fails at level 4**.

**2.2 Money frontier** (levels x worlds, guardrail on all ten seeds; net INR per month =
wear saved - coins - failed visits x INR 30/60/120 - partial packs x INR 10/20/40;
electricity stock difference excluded, as a one-off; `docs/figures/p2_frontier.png`):

| world | level | guardrail | wear cut (corr.) | net INR per month low / mid / high |
|---|---|---|---|---|
| 8,000 | 1 | PASS | 34.0 % | 497k / 689k / 1,072k |
| 8,000 | 2 | PASS | 34.4 % | 505k / 698k / 1,086k |
| 8,000 | **3** | **PASS** | **34.8 %** | **505k / 700k / 1,089k** |
| 8,000 | 4 | fail | 35.4 % | 494k / 688k / 1,077k |
| 8,000 | 5 | fail | 35.8 % | 486k / 679k / 1,065k |
| 10,000 | 1-5 | all fail | 41.2-42.7 % | 801k-819k / 1,098k-1,117k / 1,684k-1,714k |
| 12,000 | 1 | fail | 44.9 % | 1,087k / 1,474k / 2,248k |
| 12,000 | **2** | **PASS** | **45.7 %** | **1,110k / 1,505k / 2,294k** |
| 12,000 | 3-5 | fail | 45.8-46.1 % | about 1,090k / 1,490k / 2,280k |

Stockout relative to baseline (failed visits G / b): 0.93 at 8,000 level 3, 0.94 at
12,000 level 2. **The surviving wear cut**: 34.8 % at 1.0x, none at 1.25x, 45.7 % at 1.5x
(fragile).

**2.3 Do-nothing rule per station** (offline estimate from the paired runs, not a new run;
only seeds whose baseline run recorded per-station wear; in-sample and ignoring station
interactions, so optimistic; Proposed). Rule: a station keeps Guardian's plan only if its
estimated net INR gain is above 0 and its service is not worse.

| world | level | seeds | stations left alone | network net INR per month mid: all / rule |
|---|---|---|---|---|
| 8,000 | 3 | 50-52 | 18 of 44 | 808k / 434k |
| 10,000 | 1 | 50-52 | 22 of 44 | 1,210k / 587k |
| 12,000 | 2 | 49-52 | 20 of 44 | 1,612k / 698k |

The rule leaves 18-22 stations alone and **lowers** the network's money: most stations
with a service flag also save a lot of wear. It trades money for service; it does not
improve the total.

**2.4 Shop income** (N_min, level 3, ten seeds, swap income vs the same seed's baseline):
median shop +2.7 %; worst shop -14.3 % on average (shop 43, from -76.9 % to +12.5 % across
seeds); one shop loses more than 10 %. Report only; the compensation pool is Part 4.

## Weak points
- Everything is development, on the seeds used to choose the level. No blind test yet.
- The passing verdicts are close calls: at 1.25x and 1.5x, pass or fail comes down to
  whether a mean near zero is just positive or just negative. Upper bounds on partial packs
  are above the +0.5 limit for every level in every world.
- The 1.5x result is not monotone (levels 1 and 3 fail, 2 passes).
- The wear cut depends most on an unmeasured input: hours at 90 %+ today.
- The do-nothing estimate is in-sample, on 3-4 seeds, without terminal correction.
- Summer covers May only, not June.
- Chargers per pack, swaps per driver and pack price are all assumptions (mentor
  questions).

## Acceptance log entries added this session
ADR 025 seeds; guardrail pre-registration and attempts 0-3, two amendments and the
verdict; the Part 2.2 pre-registration, shutdown rerun note and result; the Part 1b.3 joint
check (registered, then run); the World v3 before/after test (registered, not run); level 4R
(Session 11); the demand censoring comparison (Session 11); Lane A scenario-MPC
(Session 11).

## For Codex
- Scenario API, lost-demand hook, Lane A scenario-MPC and the proposer interface: see
  `docs/progress.md`, "For Codex (Session 10)".
- New defaults (all off; no change to default behaviour): `scheduler.rush_protect_q`,
  `scheduler.partial_headroom_min`, `scheduler.risk_quantile`; brain flags `lost_demand`,
  `mpc`; `world.version: v2` (v3 opt-in).
- The policy hook `on_lost_demand(world, station, now, kind, amount)` is called (through the
  guarded view) on any policy that defines it.
- Your hook requests were not implemented: branch `codex/learning` is not on origin.
- Level 3 (not 4) is the guardrail-passing level at N_min.

## World v3
See `docs/reports/world_v3.md` (built behind `world.version: v3`, default v2; Delhi and
Gurugram inputs; before/after test registered, not run) and `docs/data_provenance.md`.

## Side work: brain rules
See `docs/brain/rules_catalogue.md` (smoke results and Session 10 verdicts: B5 and B8
dropped, B1 off pending a capped retune, B3 kept as level 4R's floor),
`docs/brain/session11_ablation_plan.md` and `docs/brain/mpc.md` (Lane A). All flags default
off; no result claims.
