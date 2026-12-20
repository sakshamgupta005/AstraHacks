# Lane A: scenario-MPC brain (Proposed; flag `mpc`, default off)

Status: built in Session 10, not tuned, no results. Registered for Session 11 in
`docs/acceptance_log.md` ("Session 11 Lane A").

## Loop
forecast -> optimise on scenarios -> apply the first step -> replan (the approach that won
the CityLearn 2021/2022 control challenges). Per open station with a free charger, every
`forecast.refresh_min` (10 min):
1. state from the guarded world view: full packs, packs on charge (slots to full), waiting
   packs (slots to full), chargers;
2. N hourly demand paths from `sample_demand_scenarios` (Guardian's own forecast: P50 plus
   a block of the station's recent errors), split into 15-min slots;
3. scenario MILP (`model.py`), HiGHS through `scipy.optimize.milp`;
4. apply only the starts at slot 0; staff starts against the advice are kept; if the solve
   fails the proposer's plan stands (`MPC_FALLBACK`);
5. the shield (if on) can still add charging.

## Model (`src/bg/brain/mpc/model.py`)
- Decisions: x[d, s] = how many waiting packs of charge class d (d slots to full) start at
  slot s. Interchangeable packs, so one integer per class and slot (not per pack).
- Per scenario (continuous recourse): packs handed out, returned packs put on charge, full
  packs on the shelf.
- Constraints: stock balance; a pack handed out comes back empty; chargers per slot
  (including packs already charging); rush-hour lock: in the station's forecast rush slots,
  at least as many present packs finished as baseline (every pack on charge as soon as a
  charger frees) would have.
- Cost per scenario (INR): holding wear x full-pack slots + stockout penalty x drivers not
  served a full pack (a stockout or a partial pack). Risk: expected cost over scenarios, or
  CVaR (mean of the worst (1 - alpha) share).
- Piecewise-linear wear: the hold cost is the ledger estimator's calendar fade for one pack
  at full instead of at its return charge, at the current ambient temperature
  (`bg.brain.rules.hold_cost_per_hour`), i.e. linear in full-pack-slots with one slope per
  temperature, refreshed at every replan. Cycle wear is the same whatever the start time, so
  it is left out.

## Structure borrowed from EV2Gym (`ev2gym/baselines/mpc/`)
A planner rebuilds the state from the environment at every call, builds the horizon
problem, returns only the first step, and falls back to a safe action when the solve
fails. Differences: EV2Gym's MPC knows arrivals and departures (and uses Gurobi); here
demand is uncertain and comes from scenarios, and the solver is HiGHS (open source).

## Solver and speed (40-pack station, 10 chargers, one thread)
- All-integer model: HiGHS 7-20 s, CP-SAT 10-32 s, same optimum. HiGHS chosen.
- Continuous recourse (current): 12 h: 0.3 s (10 scenarios), 0.6 s (20), 1.2 s (40);
  24 h: 0.8 s, 1.7 s, 3.6 s. CVaR adds about 20-40 %.
- Over about 1 s per station per replan is slow for 44 stations. The fix for later: a fast
  student model trained on this planner's own decisions (it sees the same inputs, so the
  decisions are learnable).

## Knobs (`src/bg/brain/mpc/param_space.yaml`)
Scenario count, horizon, stockout penalty, risk level (CVaR alpha), rush-hour lock, solve
time limit. Defaults are assumptions; Session 11 tunes them on seeds 43-52 only.

## Crash check (Session 10, development, not a result)
Seed 43 (tuning), N_min (8,000 packs, 1,852 drivers, 44 stations), level 4 + `mpc`, 3 days
(the forecaster needs 2 days of swaps, so the planner is live on day 3 only), 1 worker:
completed without error. 3,042 station solves, 0 failures; solve time median 0.23 s, P90
0.53 s, max 4.8 s (default knobs: 12 h, 20 scenarios). No wear or service number is read
from this run.
