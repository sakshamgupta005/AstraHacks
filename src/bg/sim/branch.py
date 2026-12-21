"""Hand a warmed-up world over to a Guardian arm (Session 12, Part A).

The warm-up runs Guardian at level 0 (`scheduler.zero_holdback=1`): it charges exactly like
the baseline (CRN A/A: identical, Session 11) while its forecaster learns from the swap
records it observes. One warm-up snapshot therefore serves every arm:

- baseline arm: restore and keep going (level 0 == baseline);
- Guardian arm: restore, then `handover(world, sets, nudges)`, which builds a scheduler with
  the arm's knobs and carries over everything the warm-up scheduler learned (forecaster,
  swap log, pair counts, RNG). Only Guardian knobs may change, never world behaviour.

A fresh nudge engine starts at hand-over (nothing to learn while nudges were off).
The scheduler's own logs (valve_log, fallback_hours, notices, ...) stay cumulative from day 1.
"""

from __future__ import annotations

from typing import Any

from bg.forecast.model import ForecastParams
from bg.sim.policies.scheduler import OvernightScheduler
from bg.sim.v2.guard import GuardedPolicy
from bg.sim.v2.sources import registry

# set from params in OvernightScheduler.__init__ (everything else is learned state)
PARAM_ATTRS = {
    "params",
    "cfg",
    "lookahead",
    "noise",
    "intent_weight",
    "compliance",
    "name",
    "refresh_s",
    "cfg_full",
    "morning_floor",
    "rush_q",
    "rush_ratio",
    "partial_headroom_min",
    "zero_holdback",
    "risk_q",
    "risk_top",
    "notice_hour",
    "staging",
    "stage_level",
    "t1",
    "t1_ratio",
    "shared_km",
    "field_ratio",
    "clusters",
    "_cfg_s",
    "c_rate",  # BaselinePolicy (charging.*)
    "target",
    "full_soc",
}


def handover(world: Any, sets: list[str], nudges: str = "off", seed: int | None = None):
    """Switch the restored world to a Guardian arm. `sets` are "key=value" Guardian knobs
    (scheduler.*, staging.*, forecast.*, nudge.*, ...). Returns (scheduler, nudge engine)."""
    old = world.policy._p
    if not isinstance(old, OvernightScheduler):
        raise TypeError("warm-up must run Guardian at level 0 (scheduler), not the baseline")
    params = world.p
    world_keys = registry()
    for kv in ["scheduler.zero_holdback=0", *sets]:
        k, v = kv.split("=", 1)
        if k in world_keys:
            raise ValueError(f"{k} is world behaviour (sources.yaml): not a Guardian knob")
        params.override(k, v)
    new = OvernightScheduler(params)
    fresh = OvernightScheduler(params)
    fresh._setup(world)  # clusters for this arm's shared-reserve radius
    for k, v in old.__dict__.items():
        if k not in PARAM_ATTRS:
            new.__dict__[k] = v
    new.clusters = fresh.clusters
    if new.fc is not None:
        new.fc.fp = ForecastParams.from_params(params)
    world.policy = GuardedPolicy(new, world)
    eng = None
    if nudges != "off":
        from bg.learn.nudge import NudgeEngine

        eng = NudgeEngine(params, nudges, world.seed if seed is None else seed)
        eng.planner = new
        world.attach_nudger(eng)
    return new, eng
