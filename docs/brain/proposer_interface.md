# Proposer interface (for Codex)

Status: **Proposed** (Session 10 side work). Code: `src/bg/brain/pipeline.py`.

Guardian's decision step is a pipeline: **observe → forecast → propose → shield → act**.
The proposer is pluggable; the shield is fixed, deterministic and can only add charging.
A learned model (Codex, `codex/learning`) plugs in as the proposer and keeps the shield.

## What a proposer must provide

A proposer is any object with the charging-policy methods the simulator already calls
(`src/bg/sim/policies/base.py`):

```python
class Proposer:
    def plan_charging(self, world, now) -> list[ChargeCommand]: ...  # the plan for this step
    def pick_handout(self, world, station) -> int | None: ...  # pack to hand over
    def pause_charging(self, world, now) -> list[int]: ...  # optional, default []
    def on_swap(self, world, station, now, driver=None, soc_in=None, b_in=None) -> None: ...
```

`ChargeCommand(battery, c_rate, target_soc)`: start charging pack `battery` now. In the
brief's terms `propose(state) -> plan` is `plan_charging(world, now)`: `world` is the
guarded `WorldView` (hidden attributes raise `HiddenTruthError`), so a proposer sees
exactly what Guardian may see.

The simplest learned proposer subclasses or wraps `OvernightScheduler` and replaces
`plan_charging`; `pick_handout` can stay the inherited oldest-ready-first rule.

## How it is wrapped

```python
from bg.brain.pipeline import BrainPolicy

policy = BrainPolicy(my_proposer, params, flags={"shield": True, "b2_conformal": True})
```

`BrainPolicy` forwards unknown attributes to the proposer (stats, forecasts), so the
simulator's reports keep working. With every flag off it returns the proposer's plan
unchanged (tested: `tests/brain/test_brain.py::test_flags_off_is_exact_passthrough`).

## What the shield guarantees

For each open station, over the next 3 hours: full packs + packs on charge that finish in
time + packs the proposer started that finish in time ≥ the floor (calibrated band at the
station's quantile). If not, it starts the fullest waiting packs on free chargers and logs
`SHIELD_OVERRIDE`. It never removes a proposer's command. A learned proposer that
under-charges is caught here; one that over-charges is not (that is a wear question for
the ablation, not a safety one).

## Reason codes

Every decision the pipeline changes is logged as (time, station, code, detail):
`SHIELD_OVERRIDE`, `FALLBACK_STALE_DATA`, `FALLBACK_DRIFT`, `CHARGE_WARM`, `HOLD_COLD`,
`HOLD_HOT`, `REPLAN_SURPRISE`. A learned proposer should add its own codes for its own
decisions (for the frontend and voice channel); the pipeline does not invent them.

## Run it

`uv run python -m bg.brain.smoke --flags shield,b2_conformal -- <scripts/part1_probe.py args>`
