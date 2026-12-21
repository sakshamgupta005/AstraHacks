"""Session 12 Part A: snapshot + restore + N days == uninterrupted run, bit for bit."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from types import FunctionType, MethodType

import numpy as np
import pytest

from bg.common.config import load_params, load_sim_config, project_root
from bg.sim.snapshot import restore, snapshot
from bg.sim.v2 import sources

T0 = datetime(2027, 2, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean_overlay():
    """run() and restore() set the module-level v4 overlay: never leak it into other tests."""
    saved = dict(sources._OVERRIDE)
    yield
    sources._OVERRIDE.clear()
    sources._OVERRIDE.update(saved)


DT = 120.0
WARM_H, MORE_H = 30, 20  # warm-up crosses a local midnight (forecaster day roll)


def _world(seed: int):
    from bg.learn.nudge import NudgeEngine
    from bg.sim.policies.scheduler import OvernightScheduler
    from bg.sim.v2.world import WorldV2

    cfg, p = copy.deepcopy(load_sim_config()), copy.deepcopy(load_params())  # cached loaders
    cfg["world"]["crn"] = True
    pol = OvernightScheduler(p)
    w = WorldV2("gurugram", cfg, p, pol, T0, 300, seed, story=False)
    eng = NudgeEngine(p, "learn", seed)
    eng.planner = pol
    w.attach_nudger(eng)
    return w


def _same(x, y, path="w", seen=None) -> list[str]:
    """Deep, exact comparison of two object graphs: arrays (NaN-aware), RNG states, dict
    order, set contents, every attribute. Guardian's WorldView is rebuilt on restore: skipped."""
    from bg.sim.v2.guard import WorldView

    seen = set() if seen is None else seen
    if id(x) in seen or isinstance(x, WorldView):
        return []
    seen.add(id(x))
    if type(x) is not type(y):
        return [f"{path}: type"]
    if isinstance(x, np.ndarray):
        ok = x.shape == y.shape and np.array_equal(x, y, equal_nan=x.dtype.kind in "fc")
        return [] if ok else [path]
    if isinstance(x, np.random.Generator):
        return [] if x.bit_generator.state == y.bit_generator.state else [f"{path}: rng"]
    if isinstance(x, dict):
        if list(x) != list(y):
            return [f"{path}: keys"]
        return [d for k in x for d in _same(x[k], y[k], f"{path}[{k!r}]", seen)]
    if isinstance(x, (list, tuple)):
        if len(x) != len(y):
            return [f"{path}: len"]
        return [
            d
            for i, (u, v) in enumerate(zip(x, y, strict=True))
            for d in _same(u, v, f"{path}[{i}]", seen)
        ]
    if isinstance(x, (set, frozenset)):
        return [] if x == y else [f"{path}: set"]  # contents (sim code never iterates them)
    if hasattr(x, "__dict__") and not isinstance(x, (type, FunctionType, MethodType)):
        return _same(vars(x), vars(y), path, seen)
    if hasattr(type(x), "__slots__") and not isinstance(x, (int, float, str)):
        return [
            d
            for k in type(x).__slots__
            for d in _same(getattr(x, k, None), getattr(y, k, None), f"{path}.{k}", seen)
        ]
    if isinstance(x, float) and x != x and y != y:
        return []
    return [] if x == y else [f"{path}: {x!r} != {y!r}"]


def _step(w, hours):
    for _ in range(int(hours * 3600 / DT)):
        w.step(DT)


@pytest.mark.parametrize("seed", [3, 5, 8])
def test_restore_matches_uninterrupted_run(seed, tmp_path):
    a = _world(seed)
    _step(a, WARM_H + MORE_H)

    b = _world(seed)
    _step(b, WARM_H)
    snapshot(b, tmp_path / "w.pkl")
    del b
    sources._OVERRIDE[next(iter(sources.registry()))] = 0.123  # must be put back by restore
    sources._OVERRIDE.clear()
    c, _ = restore(tmp_path / "w.pkl")
    _step(c, MORE_H)

    assert c.policy._p.fc.days, "forecaster history must survive the snapshot"
    assert c.nudger_raw.planner is c.policy._p, "shared objects stay shared"
    assert _same(a, c) == []


def test_handover_keeps_learned_state_and_changes_only_guardian_knobs(tmp_path):
    from bg.sim.branch import handover

    w = _world(4)
    w.p.override("scheduler.zero_holdback", "1")
    _step(w, WARM_H)
    fc = w.policy._p.fc
    snapshot(w, tmp_path / "w.pkl")
    r, _ = restore(tmp_path / "w.pkl")
    new, eng = handover(r, ["scheduler.cover_quantile=0.7"], nudges="learn")
    assert r.policy._p is new and not new.zero_holdback
    assert len(new.fc.days) == len(fc.days) and new._swap_log == w.policy._p._swap_log
    assert float(r.p("scheduler.cover_quantile")) == 0.7 and eng.planner is new
    _step(r, 2)
    with pytest.raises(ValueError):
        handover(r, [f"{next(iter(sources.registry()))}=0.5"])  # world behaviour, not a knob


@pytest.mark.skipif(
    not (project_root() / "data" / "external" / "stations").exists(),
    reason="World v3/v4 inputs not present (data/external/)",
)
def test_v4_run_restore_matches(tmp_path):
    """The run() path on world v4 (sites, traffic, transit), Guardian + nudges + CRN."""
    import sys

    sys.path.insert(0, str(project_root() / "scripts"))
    import sim_v2_run as R

    kw = dict(story=False, drivers=400, stations=12, world_version="v4", crn=True)
    kw |= dict(nudges="learn", sets=["scheduler.zero_holdback=0"])
    for days, cut in ((2.01, 2), (1.01, 1)):
        R.run("v2", "delhi", 1500, days, 44, "scheduler", "2027-02-01", None,
              save_at_day=cut, save_to=tmp_path / f"d{cut}.pkl", **kw)  # fmt: skip
    a, _ = restore(tmp_path / "d2.pkl")
    b, _ = restore(tmp_path / "d1.pkl")
    tick = float(b._run_cfg["modes"]["fast_forward"]["tick_s"])
    for _ in range(int(round(86400 / tick))):
        b.step(tick)
    assert _same(a, b) == []
