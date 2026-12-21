# Stage 3 follow-up: explicit charging start slots

**Offline validation · Implemented and measured.** The earlier controller let each pack
defer its plug request once by five minutes. The new models propose a start slot on a
five-minute grid up to 24 hours from the observed request, bounded by the replay horizon.
That removed the action cap. Both new models cut more estimated station wear, and both
failed the original service gate on at least one trace. The graph passed four of six
traces. The trees passed zero. Neither new policy qualifies for adoption.

## Paired results

The six evaluations use the same trace settings as the [original report](learn_report.md):
Delhi, three shops, 24 hours, seeds 50000–50002 at both fleet sizes. The original traces
were regenerated at `21906ff` with simulator base `c3c0a5f`. All visit counts, failed
visits, partial-pack counts, and printed wear percentages matched the original report at
its reported precision before comparison. The teacher and the replay ledger are shared.
Wear cuts are relative to each trace's baseline station wear, including the original
correction for unfinished charging. They exclude driving wear.

| Packs | Seed | Teacher before and after | Trees before | Trees start slot | Graph before | Graph start slot |
|---:|---:|---:|---:|---:|---:|---:|
| 8,000 | 50000 | 27.894% | 0.203% | 10.785% | 0.154% | 1.371% |
| 8,000 | 50001 | 10.551% | 0.241% | 9.774% | 0.129% | 7.931% |
| 8,000 | 50002 | 18.070% | 0.242% | 13.638% | 0.104% | 3.178% |
| 10,000 | 50000 | 25.453% | 0.184% | 8.858% | 0.133% | 0.779% |
| 10,000 | 50001 | 12.130% | 0.167% | 9.108% | 0.108% | 3.557% |
| 10,000 | 50002 | 18.169% | 0.212% | 11.670% | 0.122% | 1.515% |
| 8,000 | Mean | 18.838% | 0.229% | 11.399% | 0.129% | 4.160% |
| 10,000 | Mean | 18.584% | 0.188% | 9.879% | 0.121% | 1.950% |

The original gate requires failed visits and partial packs to each stay at or below
baseline on **every** trace. The table gives failed visits / partial packs / unfinished
charge orders. The teacher matched baseline service and completed every charge order.
Both five-minute models matched baseline service on all six traces. Unfinished orders
retain the original accounting correction and are reported separately from the gate.

| Packs | Seed | Baseline | Trees start slot | Graph start slot |
|---:|---:|---:|---:|---:|
| 8,000 | 50000 | 0 / 0 / 0 | 4 / 5 / 8 | 0 / 0 / 0 |
| 8,000 | 50001 | 2 / 2 / 0 | 41 / 52 / 155 | 54 / 64 / 145 |
| 8,000 | 50002 | 1 / 0 / 0 | 11 / 10 / 69 | 1 / 0 / 0 |
| 10,000 | 50000 | 0 / 0 / 0 | 1 / 1 / 9 | 0 / 0 / 0 |
| 10,000 | 50001 | 0 / 0 / 0 | 41 / 54 / 148 | 22 / 28 / 32 |
| 10,000 | 50002 | 1 / 0 / 0 | 4 / 4 / 58 | 1 / 0 / 2 |

## Method and limits

The trees and graph learned directly from the teacher's start slots for 7,261 observed
plug requests on the original development traces, seeds 100–106. The features are pack
telemetry, inventory and charger occupancy at the request, the existing forecast,
and observed neighbour context. Only the labels use the teacher's hindsight. The models
scheduled 5,365 and 4,379 validation requests more than five minutes ahead, respectively.
The longest requested delays were 13 hours 30 minutes for the trees and 11 hours 10
minutes for the graph.

The replay checks charger capacity and opening at execution. It can advance a scheduled
start when observed ready stock drops below P90 plus one pair. Direct start-slot imitation
replaces the old short-rollout risk head, so this measures the new action and training
setup together. Recorded visits, assigned packs and stranded counts remain fixed. The
stock guard was too late to prevent shortfalls, especially on seed 50001. A policy that
can act earlier on charging lead time needs its own development and validation cycle.

## Reproduction

Regenerate the original Stage 3 traces, teacher arrays, datasets and five-minute
validation report from `21906ff` using the original report's commands. From the rebased
learning branch, run the comparison against that output root.

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  uv run --locked --extra learn python -m scripts.learn.start_slots \
  /path/to/learn-reproduction --out data/stage3-start-slots
```

The report JSON has per-trace baseline, teacher, old and new policies. The per-request
JSONL records the requested slot and actual start tick separately.
