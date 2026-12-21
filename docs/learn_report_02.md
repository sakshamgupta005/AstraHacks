# Guardian learning 02 · Charging in the simulator

## Sanity check · Validation · Implemented and measured

**Interim validation.** The rule copy came within 0.055 points of level 4.
Neither hindsight student beat the rule. Rush and scenario experiments are in
progress. See [requests for Claude Code](#requests-for-claude-code).

| Policy | Corrected wear cut | Raw wear cut | Failed visits | Partials per 1,000 |
|---|---:|---:|---:|---:|
| Baseline | 0% | 0% | 60.20 | 8.66 |
| Level 4 | 7.41% | 11.06% | 44.10 | 5.39 |
| Hindsight teacher | 16.45% | 21.70% | 60.20 | 8.66 |
| Rule copy | 7.36% | 11.00% | 44.50 | 5.49 |
| Hindsight LightGBM | 7.19% | 10.75% | 46.55 | 5.94 |
| Hindsight GNN | 6.48% | 9.44% | 45.10 | 5.58 |

The comparison uses the entire Delhi network as one cluster. Each policy sees
the same initial world, shocks and seed. Its charging decisions can change queues,
routes and subsequent handouts. Identical realised visits would require holding
those reactions fixed. We pair by world, never by selectively matching completed
visits. All 20 seeds from 50000 through 50019 are included.

Each row is the mean of 20 whole-run results. A positive cut saves wear. The
primary column uses the repository's signed terminal restoration. Failed visits
count a short visit once even for a pair, plus station strandings. Partials are
individual short packs per 1,000 packs handed out. This avoids dividing a pack
count by pair visits. The separate raw column shows sensitivity to restoration.

## What was broken · Development and validation · Implemented and measured

**The one-delay action could not reproduce the rule planner.** The old controller
could postpone an order once for five minutes. The teacher could wait repeatedly.
Local action values assumed the same handouts, held temperature fixed and priced
station residence only. The earlier validation figures of 0.229% and 0.129%
belong to that different metric. They cannot measure a gain from this change.

**Horizon.** The earlier validation lasted 24 hours starting at 05:30 local.
Level 4 only starts scheduling once the first local day rolls over, leaving
about 5.5 hours in that test. This run includes 48 hours. The first 18.5 hours
show only 0.11% raw wear savings for level 4, followed by 18.90% over the
remaining 29.5 hours. The earlier 35% estimate came from a much longer run.
The new comparison includes the cold start in every row.

**Endpoint.** The old teacher required the same final charge on each individual
pack, often before a shop closed for the night. The new runs charge the wear
cost of restoring missing energy and ready stock once at the end. On average
baseline ended with 4,553 ready packs, level 4 with 1,507 and the hindsight
teacher with 244. Restoration reduced the teacher's apparent cut by 5.25 points.
The Part 1 correction is still an estimate. It prices the energy gap from
baseline cycling that includes discharge and misses some final charging
increments. This matters particularly with a coarse simulation step.

**Units and ageing.** Each arm uses the same simulator sum of calendar and
cycle SoH percentage points for every pack on every tick, including driving.
The numerator and denominator cover the same fleet and time. The evaluator
uses `scripts.part1_report.corr` on the outputs of `scripts.part1_probe`.
The model has no access to ageing truth. We did not optimise a per-pack-hour
rate or add a service penalty to the wear score.

**Boundary and service.** All 44 stations, 1,852 drivers and 8,000 packs run
together with demand-based initial stock and full shop compliance. Drivers
can leave a neighbourhood without disappearing from the accounting. The
old teacher preserved each outgoing pack and fixed charger order. That forced
more work than preserving service required. The new teacher holds a reserve
for future handouts and lets interchangeable packs substitute for one another.
Its failed visits and partial packs matched baseline on every validation seed.

**Hindsight.** A baseline callback records the time and station of every pack
handout, including both halves of a pair. At each open shop the teacher covers
the next six hours in full. For later deadlines it credits one turnaround per
plug per six hours until closing, takes the maximum remaining need across the
deadlines and keeps six extra packs. Ready and charging packs count against
this target. It starts rested packs in FIFO order on available chargers.
It knows the baseline demand tape from the start and leaves nudges off to keep
that tape relevant. This is perfect information about recorded demand and a
conservative scheduling heuristic. It is not proof of a global optimum or of
knowledge of how drivers would react to every possible counterfactual.
The teacher beat level 4 on wear on all 20 seeds. Its raw savings before and
after the first midnight were 9.59% and 30.37%. Some of its advantage comes
from acting before the forecast has a history.

## Behaviour cloning · Development · Implemented and measured

The action is the number of orders to start at a station during a ten-minute
forecast interval. At each refresh the model sees inventory, available plugs,
waiting charge levels, time, opening state, pair share, firm bookings, demand
over several horizons, peak size and timing, upper cover, surplus and valve
state. It receives no baseline history, future labels, hidden driver fields,
seed or teacher action. Highest-charge waiting packs get priority. Chargers
stay occupied until the simulator completes or interrupts the session.

The rule copy trains on the actual level 4 commands. Both subsequent candidates
train on the hindsight teacher's commands. Each label source provides 46,728
station slots from development seeds 100–105 after forecast warm-up. Nonzero
commands receive five times the weight. LightGBM predicts log starts with
absolute loss. The graph network learns station embeddings and pools messages
from nearby registered stations and the redirect destination before predicting
log starts with squared loss. The graph is station-level because actions now
apply to stations. Neither model receives the other policy's queue.

## Closed loop and rush protection · Validation · Implemented and measured

The wrapper inherits the level 4 forecast, safety valve, warm-up and full
nudges. It replaces the deadline queue with model orders. Each new forecast
can renew a hold. Every simulation tick the shield adds orders for uncovered
P90 demand over a typical charge lead, extending through the peak hour if it
is near. It counts packs due to finish within a charge lead. The lock also
suppresses discretionary orders and fills all available plugs with rested
packs when the current hour reaches 80% of the station's positive forecast
peak or the peak falls within the rounded-up lead time. The planner supports
unattended starts. Existing charging sessions continue.

A start cannot instantly create a full pack. We audit actual ready stock at
each rush refresh against both the forecast and the paired baseline. This
distinguishes enforcing an order from guaranteeing an inventory outcome.

## Decision rule · Validation

The acceptance log at `c3c0a5f` lists older tolerances and no paired upper-bound
formula. [ADR 026](decisions/026-closed-loop-learning.md) records the substitute.
For each service metric subtract baseline within each seed. Use the mean
difference plus the one-sided 95% Student t critical value times the standard
error over 20 seeds. Require all upper limits to be at most zero, including
the raw partial count and the rate. Require at least two percentage points
of additional mean corrected wear reduction over level 4. These are validation
comparisons, with no blind or public claim.

### Tick sensitivity · Development · Implemented and measured

The matched validation experiment sets the fast-forward tick in memory to five
minutes for all policies. The simulator default is 30 seconds. On development
seed 100 we repeated the controls at both resolutions. The ordering survived,
but service changed materially. Do not extrapolate the validation service
bounds to the standard tick.

| Tick | Policy | Corrected cut | Failed visits | Partial packs |
|---|---|---:|---:|---:|
| 300 s | Baseline | 0% | 77 | 123 |
| 300 s | Level 4 | 7.44% | 77 | 113 |
| 300 s | Teacher | 14.89% | 77 | 123 |
| 30 s | Baseline | 0% | 76 | 124 |
| 30 s | Level 4 | 7.42% | 88 | 140 |
| 30 s | Teacher | 15.12% | 76 | 124 |

### Reproduction · Development and validation · Implemented and measured

Use a fresh output root. The probe installs evaluation instrumentation for a
single process. Run each arm in a separate process. All training and analysis
dependencies are in the existing learning environment. Task 02 adds no packages.

```bash
set -e
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
root=data/closed-reproduction
run_world() {
    uv run --extra learn python -m scripts.learn.closed "$1" "$2" --root "$root"
}
for arm in baseline rule teacher; do
    for seed in {100..105} {50000..50019}; do run_world "$arm" "$seed"; done
    uv run --extra learn python -m scripts.learn.closed "$arm" 100 --root "${root}-native" --tick 30
done
uv run --extra learn python -m scripts.learn.fit_closed rule --root "$root"
for seed in {50000..50019}; do run_world clone "$seed"; done
uv run --extra learn python -m scripts.learn.fit_closed teacher --root "$root"
for arm in trees graph trees_lock graph_lock clone_lock; do
    for seed in {50000..50019}; do run_world "$arm" "$seed"; done
done
uv run --extra learn python -m scripts.learn.score_closed --root "$root"
BG_WALL_PATHS=tests/learn uv run --extra learn pytest -q -rs
```

## Requests for Claude Code

- Publish the canonical paired service bound and direct per-visit and per-pack
  denominators. Include strandings and deliberately accepted light packs separately.
- Expose a supported policy factory, charger acceptance logs and a checkpoint
  after warm-up. This would remove the need for a process-local runner wrapper
  and allow branches to start from identical driver and shop state.
- Expose a causal baseline inventory estimate and the supported rush guardrail.
  Orders can be blocked by rest times, occupied plugs or outages. Include enough
  telemetry to audit missed reserve targets before dispatch.
- Separate charging and discharge wear and include the last charging increment
  in the energy counter. Provide a restoration calculation against end inventory.
