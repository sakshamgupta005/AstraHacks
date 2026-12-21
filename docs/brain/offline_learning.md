# Offline planning and learning

These entry points read existing exports or caller-supplied snapshots. Their output is
development evidence for the specified input. Keep the proposed models outside the live
policy until their recorded-data checks and paired service and wear evaluations are ready.

## Recorded run exports

Run these from the checkout with `uv run python -m` and the module and arguments below.

| Module | Inputs | Output |
|---|---|---|
| `scripts.learn.forecast_backtest` | Run directory with `meta.json` and `bots.npz`, plus `--train-until`, `--calibration-until`, `--rush-hours` | Overall and rush-hour MAE, P10–P90 coverage and interval width for Tweedie, last week, and the seven-day seasonal mean |
| `scripts.learn.follow_through_backtest` | One or more run directories with `offers.jsonl` | Driver-held-out Brier score, log loss and reliability bins for completed target swaps |
| `scripts.learn.arrival_backtest` | Run directory with `meta.json`, `bots.npz` and `arrivals.npz`, plus `--held-out-from-hour` and optional `--busy-days` | Timing-window calibration, false-imminent calls, correct no-swap-today calls, and station shortlist accuracy on logged checks |

Forecast split indices count complete local clock hours. Supply rush hours before scoring.
Arrival splits are elapsed hours from the run start. Busy-day values are local day indices
with the run's opening local date at zero. An incomplete observation window stays out of the
arrival evaluation. For follow-through, incomplete and superseded windows stay out of model
fitting. A fully observed window without a recorded swap is a negative for completed service
within the window. Reported target visits remain available as a separate log field.

## MPC snapshots and cluster replay

`scripts.learn.mpc_student_backtest --train TRAIN.jsonl --test TEST.jsonl --knobs KNOBS.json`
expects one JSON object per station decision. Use a distinct `run_id` for each recorded run.
The `stock` object uses `chargers`, `full_now`, `finishing`, `waiting_slots`, `waiting_ids`,
and `return_slots` from the existing station MPC. `demand` is a scenario-by-slot matrix from
the forecast, `rush` is a Boolean mask by slot, and `hold_rupees_per_pack_slot` is the MPC's
holding cost. The replay uses the same MPC inputs for the teacher and student. When omitted,
`--knobs` defaults to the project's station MPC knobs.

`scripts.learn.cluster_replay SNAPSHOT.json` compares joint proposals with charging-only
under the same inventory model. The snapshot contains `stations`, `redirects`, and
`stockout_rupees`. Station rows use `ClusterStation`, with `stock` in the same format as
above. Forecast demand includes the candidates' original swaps. Supply chargeable stock and
opening hours for the horizon and deduct existing reservations from ready stock. The
`local_service_floor` is the no-redirect service capacity to preserve.

Each redirect row describes one eligible driver and destination in `RedirectCandidate`.
Supply `follow_through` for each offer, or pass `--train-offers RUN_DIR ...` and include an
`OfferFeatures` object in each row as `features`. Only the first slot's actions are eligible
for application. The planner reports modeled cost and expected unserved packs. These
quantities use forecast inputs and the supplied costs, including the agreed stockout penalty.
