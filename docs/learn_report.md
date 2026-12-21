# Guardian learning report through Stage 3

The [start-slot follow-up](learn_report_03.md) reruns this offline comparison with longer
actions and reports both sets of results under the same paired service gate.

**Validation · Implemented and measured in offline replay.** Keep LightGBM for the
next experiment. It saved more estimated station wear than the graph model on every
paired trace. The improvement was small. Both matched baseline failed visits and
partial packs on every trace. **Neither has demonstrated safe service in a live
simulation.** Recorded visits and stranded drivers stay fixed in this test. The
controller can delay each plug request once, while the teacher can delay repeatedly
with hindsight.

**Development · Implemented and measured.** Branch `codex/learning`, simulator
`c3c0a5f`, Delhi from 1 February 2027. The default is 8,000 packs with 1,852 drivers,
44 stations, demand-based initial stocking and full shop compliance. Fleet counts
are parameters. This is a reference scenario, not proof of a network minimum. Any
earlier 5,000-pack output is discarded. None entered this pipeline. No blind tests,
DAgger, learning curves or later stages ran.

**Development and validation · Implemented and measured.** The pipeline accepts
training seeds 100–999 and validation seeds 50000–50099. It rejects all other seeds,
including the reserved test block 60000–69999 and Claude Code’s blind block from
400000 onward.

## Validation results · Implemented and measured

The same checkpoint saw three held-out seeds at both inventories. Each cluster has
three shops and covers 24 hours. Failed visits count a partial visit once or a
stranding. Partial packs count each short pack. **The service columns apply to
baseline, teacher, trees and graph alike.** Each wear column is the whole-trace
percentage reduction in estimated station wear relative to its own baseline, after
charging any unfinished balance. The oracle column projects simulator timing onto
that same ledger. These figures exclude driving wear.

| Packs | Seed | Visits | Failed | Partial packs | Teacher | Oracle timing | Trees | Graph |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 8,000 | 50000 | 186 | 0 | 0 | 27.89% | 34.37% | 0.203% | 0.154% |
| 8,000 | 50001 | 212 | 2 | 2 | 10.55% | 22.20% | 0.241% | 0.129% |
| 8,000 | 50002 | 168 | 1 | 0 | 18.07% | 32.97% | 0.242% | 0.104% |
| 10,000 | 50000 | 175 | 0 | 0 | 25.45% | 31.49% | 0.184% | 0.133% |
| 10,000 | 50001 | 200 | 0 | 0 | 12.13% | 21.75% | 0.167% | 0.108% |
| 10,000 | 50002 | 163 | 1 | 0 | 18.17% | 31.18% | 0.212% | 0.122% |

Selection rejects a candidate if either service count increases on **any** paired
trace. Lower mean relative wear wins among survivors. The GNN needed to beat the
trees. At 8,000 packs the trees deferred 1,869 of 2,403 requests and the graph
deferred 1,293. At 10,000 the counts were 2,302 and 1,844 of 2,962. Unfinished
charge balances at handout or the horizon affected 5 and 1 orders respectively at
8,000, and 2 and 1 at 10,000. The ledger adds each remaining charge ramp once.

| Packs | Model | Mean wear cut | Wear MAE in SoH points per action | Stockout Brier score |
|---:|---|---:|---:|---:|
| 8,000 | LightGBM | 0.229% | 0.000118 | 0.022301 |
| 8,000 | Graph | 0.129% | 0.000177 | 0.000275 |
| 10,000 | LightGBM | 0.188% | 0.000097 | 0.022260 |
| 10,000 | Graph | 0.121% | 0.000139 | 0.000064 |

Errors average seed-level scores over feasible actions with complete follow-up.
Lower is better. The graph estimated risk better. Predicting zero risk everywhere
scores about 0.000226 and 0.000017 pooled by inventory. **Do not rely on either
model's stockout probabilities for a service guarantee.** The risk sample is sparse
and the recorded stockouts are highly correlated. Validation cluster IDs repeat
across inventories for the same seed. The two sizes are sensitivity checks.

## Stage 1 · Development · Implemented and measured

A recording baseline policy uses the existing Part 1 runner. It captures registered
stations, plugs, observed openings, telemetry, swap records and baseline commands.
The seed chooses an anchor station and the nearest shops. OR-Tools CP-SAT assigns
each baseline order to the earliest available charger and optimizes starts in
five-minute increments from that request. It keeps charger order, pack identity,
pair deadlines, opening restrictions on starts and end inventory. An in-progress
charge may finish after closing. The solver reached an optimum within these
restrictions for every development trace. All service counts equal the baseline.

| Seed | Shops | Hours | Visits | Failed | Partial packs | Solve seconds | Teacher cut | Oracle timing cut |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 3 | 24 | 344 | 0 | 0 | 0.103 | 17.92% | 32.67% |
| 101 | 3 | 24 | 174 | 9 | 0 | 0.044 | 12.24% | 22.69% |
| 102 | 3 | 24 | 230 | 3 | 5 | 0.069 | 17.80% | 33.56% |
| 103 | 3 | 24 | 166 | 1 | 0 | 0.055 | 18.25% | 34.11% |
| 104 | 5 | 48 | 375 | 2 | 1 | 0.113 | 35.60% | 42.81% |
| 105 | 4 | 24 | 200 | 3 | 4 | 0.055 | 17.65% | 32.37% |
| 106 | 3 | 48 | 422 | 1 | 0 | 0.149 | 33.99% | 43.08% |

Solve times exclude simulation and curve preparation. The tiny test has 2 shops,
6 packs and 4 steps. The latest feasible starts are [1, 2, 3] and [0, 1, 1].
The first assertion on their sum had an arithmetic error, corrected to 8. A
single plug cannot serve a simultaneous pair with only one step to charge.

### Why the teacher misses the ceiling · Implemented and measured

The simulator exposes aggregate extra ramp and waiting wear for the same cluster,
but only a fleet-wide total floor. We reproduced its backward charger waits to
the exported precision on every cluster. We priced those waits with Guardian's
existing ledger and applied the same charge ramps to all schedules. The projected
oracle allows end stock to finish charging at the horizon without opening or plug
limits. The teacher must restore it with actual plugs and opening times. Many
shops close long before the early morning end of the trace.

| Split | Packs | Mean teacher cut | Mean projected ceiling | Gap from end stock | Gap from handouts |
|---|---:|---:|---:|---:|---:|
| Development | 8,000 | 21.92% | 34.47% | 12.44 points | 0.11 points |
| Validation | 8,000 | 18.84% | 29.85% | 10.91 points | 0.10 points |
| Validation | 10,000 | 18.58% | 28.14% | 9.53 points | 0.03 points |

**Implemented but unvalidated · development and validation.** The direct comparison
against the simulator's own terminal-corrected total cluster wear remains open.
The timing projection cannot establish it. The earlier independent review of the Part 1 probe
also found overlapping charging wear in the published floor calculation.

## Stage 2 · Implemented and measured

Each row records the observable state, feasible actions, teacher label and local
consequences. [Schema and units](learn_schema.md) describe the Parquet partitions
and graph arrays. Rollouts use the simulator's 30-second charge step and the
existing ledger over up to 3 hours, with entry temperature and age held constant.
These are local replays. They cannot reproduce changed driver behaviour, shop
reactions, subsequent queue displacement or charger outages. Interrupted sessions
are rejected. Baseline bookings are zero and P10 approximates the lower tail.

| Split | Packs | Rows | Choice rows | Mixed bins / repeated bins | Choice rows in mixed bins | Majority ceiling | Always hold |
|---|---:|---:|---:|---:|---:|---:|---:|
| Development | 8,000 | 1,533,941 | 659,233 | 1,979 / 9,863 | 43.29% | 99.09% | 98.90% |
| Validation | 8,000 | 490,714 | 203,348 | 738 / 3,533 | 31.26% | 99.06% | 98.82% |
| Validation | 10,000 | 701,420 | 319,330 | 857 / 5,015 | 27.84% | 99.31% | 99.07% |

A bin can contain many holds and a single start. The majority ceiling measures
ambiguity for this coarse grouping only. Richer features may distinguish those
observations. High action accuracy alone gives little evidence of safe charging.

## Stage 3 · Development · Implemented and measured

Both candidates used the same 280,000 rows, sampled uniformly up to 40,000 per
development trace. Positive shortage targets numbered 106 for hold, 1 for start
and 2 for continue. LightGBM fits separate wear and risk heads. PyTorch Geometric
passes distance-weighted messages from nearby drivers and shops over road and
redirect links. Each model receives the same numeric inputs. Predicted wear maps
to cost through the ledger assumptions. The controller holds only for lower cost,
no greater predicted risk and ready stock covering P90 plus one pair. The single
five-minute delay matches the short rollout action. It cannot emulate the
teacher's repeated delays. Every validation decision has a JSONL explanation with
local tree contributions or gradient times input for the graph.

## Compute and verification · Implemented and measured

**Development.** Linux `bash scripts/codex_setup.sh` passed 42 tests in 5.45 s
wall time, 4.06 s inside pytest. The virtual environment and inputs were cached.
No workaround or fetch was needed. The full learning-enabled suite passed 157 tests,
including the extended wall checks. Two integration tests skipped because Compose
was unreachable. Ruff passed. The container had 2 CPU equivalents and 8 GiB RAM.
Development generation took 308 summed process-seconds, dataset construction 5 s,
trees 12.8 s and graph training 32.4 s. Concurrent runs overlap in wall time.
One launch joined two CLI arguments and another trace swapped before the first
planning callback. Separate launches and an earlier snapshot fixed both. No
world was dropped. The teacher rerun produced identical start ticks.

**Validation.** Collection took 138 and 157 summed process-seconds at 8,000 and
10,000 packs respectively. Scoring with explanations took about 14 and 16 s.
Reloading the frozen checkpoints reproduced all scores and decision counts.

**Development · Proposed.** Median collection time and stored data for a 24-hour
development trace were 47.8 s and 1.56 MiB. Simple serial projections are 40 min
and 78 MiB for 50 worlds, 2 h 39 min and 312 MiB for 200, 6 h 39 min and 780 MiB
for 500. These exclude refitting, validation and live branching. No such batch ran.

### Dependencies and reproduction · Development · Implemented and measured

The optional `learn` extra adds OR-Tools, pandas, SciPy, CPU PyTorch and
torch-geometric. Pandas and SciPy were already locked. Additional transitive
packages are absl-py, aiohappyeyeballs, aiohttp, aiosignal, attrs, filelock,
frozenlist, fsspec, immutabledict, Jinja2, MarkupSafe, mpmath, multidict,
propcache, protobuf, setuptools, sympy, tqdm, xxhash and yarl. LightGBM already
belongs to the project. No original locked package version changed. The PyTorch
index is explicit and scoped to torch.

Use a fresh output directory. The commands below reproduce the development and
validation settings above. Each collector runs in its own process because the
existing probe installs global instrumentation.

```bash
set -e
root=data/learn-reproduction
for seed in 100 101 102 103 104 105 106 50000 50001 50002; do
    args=()
    case "$seed" in
        104) args=(--size 5 --hours 48) ;;
        105) args=(--size 4) ;;
        106) args=(--hours 48) ;;
    esac
    uv run --extra learn python -m scripts.learn.collect "$seed" "${args[@]}" --root "$root"
done
for seed in 50000 50001 50002; do
    uv run --extra learn python -m scripts.learn.collect "$seed" --packs 10000 --root "$root"
done
uv run --extra learn python -m scripts.learn.teacher "$root"/*/*/trace.json
uv run --extra learn python -m scripts.learn.dataset "$root"/*/seed=*
uv run --extra learn python -m scripts.learn.train "$root"
uv run --extra learn python -m scripts.learn.evaluate "$root"
uv run --extra learn python -m scripts.learn.summary "$root"
BG_WALL_PATHS=tests/learn uv run --extra learn pytest -q -rs
```

## Requests for Claude Code

**Proposed · development.** Please provide a supported read-only observation
callback and a snapshot and restore interface for branching each action with
identical exogenous randomness. Export visit IDs, paired handouts, unsuccessful
attempts, plug interruptions, bookings and the real service guardrail. Provide
cluster-level baseline and oracle wear with consistent ramp accounting and
terminal restoration, and an evaluation-only service summary. No simulator,
acceptance-log, claims or Guardian parameter changes were made here.
