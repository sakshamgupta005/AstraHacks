# Charging decisions and outcomes

**Implemented and measured · development and validation.** This describes schema 1.
The labels below apply to both splits. All times and units are experiment settings.
See [the report](learn_report.md) for the split and measurement limits.

## Files

One partition lives under
`data/learn/{packs}-{drivers}-{stations}-{cluster size}-{hours}/seed={seed}/`.

| File | Meaning |
|---|---|
| `trace.json` | Guarded baseline swap callbacks, pack residences, registered stations, weather, observed openings and forecast snapshots. Baseline failure counts and oracle aggregates are for evaluation only. |
| `evaluation/meta.json` | Original simulator evaluation output. Never supplied to a predictor. |
| `teacher.npy`, `teacher.json` | Start tick by residence, service counters, ledger wear and comparison with oracle timing. |
| `decisions.parquet` | Zstd-compressed snapshot and action outcomes, one row per pack decision. |
| `graphs.npz` | Float32 neighbour states and separate display names indexed by graph. |
| `dataset.json` | Simulator revision, settings, split, station IDs, schema, row count, generation time and conflict counts. |
| `gbt.jsonl`, `gnn.jsonl` | Validation choices. Each line gives tick, pack, station, predicted wear, risk and wear cost per option, chosen action, reserve check, reason, top inputs and neighbours. |

The root contains training metadata, GBT model strings in JSON, the PyTorch state
dictionary and normalization tensors, validation metrics, measurements and conflict tables.
The evaluation-only outputs are kept out of both model feature lists.

## Row contract

Ticks count 30-second physics updates from the first callback at 05:30:30 IST.
Before the baseline plug request the pack can only wait. Its decision clock then
restarts at that request and runs every 10 ticks. A charge can finish between decisions.
Controller inputs are the following 17 float32 columns and the numeric graph only.

| Columns | Meaning at decision time |
|---|---|
| `soc`, `temp`, `age_days` | Charge in percent, last observed entry temperature in °C and age since commissioning at entry. |
| `ready`, `pairs`, `free`, `plugs`, `open` | Ready packs, whole pairs, available and installed plugs, observed opening flag before the batch starts. |
| `p10`, `p50`, `p90` | Three-hour pack demand. FleetForecaster supplies the last two. P10 is an approximation, max(0, 2 × P50 − P90). |
| `hour`, `weather`, `recent`, `bookings` | Local fractional hour, ambient °C, visits in the past hour with pairs counted once, zero confirmed bookings under the recorded baseline. |
| `wait_min`, `charging` | Minutes since arrival on site and active charge flag. |

Each graph has up to eight incoming neighbours. Four are the nearest GPS-observed
drivers. The other stations in the cluster use undirected shortest OSM road distance,
with the configured circuity fallback for unreachable nodes. Redirect eligibility uses
the configured straight-line radius. The six values are driver flag, driver SoC or
station P50, moving flag or recent visits, ready packs, distance in km and redirect flag.
Padded rows are zero. IDs are used only for joining and displaying explanations.
Snapshots are taken at or before the decision. No future booking is inferred.

| Excluded from model inputs | Meaning |
|---|---|
| `residence`, `pack`, `station`, `tick`, `graph` | Local episode, pack ID, local station offset, simulator tick and graph row. |
| `expert` | Integer action. 0 means hold, 1 start_charge and 2 continue. |
| `choice`, `complete` | Both hold and start are available, and the observation has three hours of follow-up available, respectively. |
| `{action}_wear`, `{action}_out` | Ledger SoH points and assigned-visit shortage flag. Null means infeasible. Both packs share the shortage if either is short. |

A local rollout integrates the simulator charge ramp until three hours or handout,
whichever comes first. Hold at a choice defers one step and resumes when open with a
plug available, including reclaiming the original plug. Other visits stay fixed. The
wear estimator counts idle, charging and ready time once. A forced action follows the
recorded plan. Rows too close to the end are saved but excluded from fitting and scoring.
Cost is predicted wear times the configured pack replacement cost divided by the
usable SoH range. It is an internal ranking estimate only.

Conflicts use the following bin widths, in field order, on rows with both choices.
SoC 10 points, temperature 5 °C, ready 10 packs, free 10 plugs, P50 5 packs, hour
3 hours and recent 5 visits. A mixed bin contains both teacher choices. The majority
ceiling is one minus the sum of minority counts divided by all choice rows.
