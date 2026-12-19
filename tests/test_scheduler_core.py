"""One planner: the API's per-pack plan and the simulator's plan are the same code."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np

from bg.scheduler.actions import station_actions
from bg.scheduler.core import SchedulerConfig, StationState, plan_station
from bg.sim.policies.scheduler import OvernightScheduler
from bg.sim.world import World

from .conftest import START


def _packs(world: World, s: int) -> list[dict]:
    inv = world.inventory
    rows = [(b, "ON_SHELF") for b in inv.ready[s]]
    rows += [(b, "CHARGING") for b in inv.charging[s]]
    rows += [(b, "ON_SHELF") for b in inv.waiting[s]]
    return [{"battery_id": int(b), "soc_pct": float(world.soc[b]), "state": st} for b, st in rows]


def test_api_plan_equals_sim_plan(sim_cfg, params):
    pol = OvernightScheduler(params)
    world = World(sim_cfg, params, pol, START, n_batteries=2000, seed=7)
    for _ in range(240):  # 2 h: returns waiting, packs charging
        world.step(30.0)
    pol._setup(world)
    rng = np.random.default_rng(1)
    cfg = SchedulerConfig.from_params(params)
    full = float(params("charging.full_soc_pct"))
    compared = 0
    for s in range(world.stations.n):
        if not world.inventory.waiting[s]:
            continue
        prof = rng.uniform(0, 12, 12)  # any demand profile: both paths get the same one
        sim = pol._deadline_plan(world, world.now, s, prof)
        _, rows = station_actions(
            _packs(world, s), prof, int(world.stations.n_chargers[s]), world.now, cfg, full
        )
        api = plan_station(
            StationState(
                world.now.timestamp(),
                int(world.stations.n_chargers[s]),
                len(world.inventory.ready[s]),
                [float(world.soc[b]) for b in world.inventory.charging[s]],
                [(b, float(world.soc[b])) for b in world.inventory.waiting[s]],
            ),
            prof,
            cfg,
        )
        assert sim == api.starts
        plugged = {r["battery_id"] for r in rows if r["action"] == "PLUG_IN"}
        assert plugged == {int(b) for _, b in sim}
        compared += 1
    assert compared >= 3


def _cfg(params) -> SchedulerConfig:
    return SchedulerConfig.from_params(params)


def test_jit_starts_late_and_holds_surplus(params):
    cfg = _cfg(params)
    now = datetime(2026, 5, 3, 17, 30, tzinfo=UTC).timestamp()
    prof = np.r_[np.zeros(9), [3.0, 3.0, 3.0]]  # closed for 9 h, then demand
    st = StationState(now, 10, 3, [], [(f"W{i}", 20.0 + i) for i in range(30)])
    p = plan_station(st, prof, cfg)
    assert p.mode == "jit"
    assert 0 < len(p.starts) < 30  # the rest is held at its returned SoC
    assert min(t for t, _ in p.starts) > now  # nothing has to start yet


def test_scarcity_falls_back_to_charge_everything(params):
    cfg = _cfg(params)
    now = 1_800_000_000.0
    st = StationState(now, 2, 0, [], [(f"W{i}", 20.0) for i in range(5)])
    p = plan_station(st, np.full(12, 10.0), cfg)  # 120 swaps vs 5 packs
    assert p.mode in ("fallback", "baseline") and len(p.starts) == 5 and p.scarce
    assert all(t <= now for t, _ in p.starts)


def test_partial_offer_rules(params):
    from bg.scheduler.offer import OfferParams, accept_prob, partial_offer

    op = OfferParams.from_params(params)

    def h(soc):
        return (100 - soc) / 50

    full = [{"key": 1, "soc": 100.0, "state": "SHELF"}]
    chg = [{"key": 2, "soc": 72.0, "state": "CHARGING"}, {"key": 3, "soc": 40.0, "state": "SHELF"}]
    assert partial_offer(full + chg, op, h) is None  # a full pack exists: no offer
    off = partial_offer(chg, op, h)
    assert off["key"] == 2 and off["wait_min"] == 33.6
    due = [dict(chg[0], cycles_since_full=op.calib_k), chg[1]]
    assert partial_offer(due, op, h) is None  # due its calibration full charge
    assert accept_prob(72, 20, 20, True, op) > accept_prob(72, 20, 80, False, op)


def test_manual_station_coordinates(tmp_path, monkeypatch):
    from bg.sim import stations as S

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "stations.yaml").write_text(
        "stations:\n  - {station_id: STN0002, lat: 28.5, lon: 77.1, source: manual}\n"
    )
    monkeypatch.setattr(S, "project_root", lambda: tmp_path)
    assert S.manual_coordinates(5) == {2: (28.5, 77.1)}
    (tmp_path / "config" / "stations.yaml").write_text(
        "stations:\n  - {station_id: STN0002, lat: 28.5, lon: 77.1}\n"
    )
    import pytest

    with pytest.raises(ValueError):
        S.manual_coordinates(5)


def test_world_without_explicit_seed_uses_config_seed():
    from bg.common.config import load_params, load_sim_config
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.world import World, sim_start

    cfg, params = load_sim_config(), load_params()
    w = World(cfg, params, BaselinePolicy(params), sim_start(cfg, "realtime"), n_batteries=500)
    assert w.seed == cfg["seed"]


def test_pair_need_counts_pairs():
    from bg.common.config import load_params
    from bg.scheduler.core import p90_need

    cfg = SchedulerConfig.from_params(load_params())
    cum = np.cumsum(np.full(6, 4.0))
    v1 = np.ceil(cum + cfg.z * np.sqrt(cfg.phi * cum + cfg.phi0)) + cfg.spare  # reserve dial
    assert (p90_need(cum, 0.0, cfg) == v1).all()  # no pairs: v1 unchanged
    pairs = p90_need(cum, 1.0, cfg)
    assert (pairs >= v1).all() and (pairs % 2 == 0).all()  # clumped demand, whole pairs


def test_valve_triggers_on_tight_station():
    from bg.common.config import load_params
    from bg.scheduler.core import valve_needed

    cfg = SchedulerConfig.from_params(load_params())
    on, why = valve_needed(2, 6.0, 0.9, cfg)  # 1 full pair, ~2.7 pairs expected
    assert on and "pairs" in why
    off, _ = valve_needed(30, 6.0, 0.9, cfg)  # 15 full pairs
    assert not off
    on2, why2 = valve_needed(1, 3.0, 0.0, cfg)  # 2W station: singles
    assert on2 and "packs" in why2


def test_starved_station_runs_like_baseline(params):
    """ADR 012: no spare packs -> Guardian starts exactly the packs baseline would, now."""
    cfg = _cfg(params)
    now = 1_800_000_000.0
    waiting = [(f"W{i}", 15.0 + 5 * i) for i in range(6)]
    st = StationState(now, 4, 1, [60.0], waiting)  # 1 full, 1 charging, 6 waiting
    p = plan_station(st, np.full(12, 6.0), cfg, pair_share=0.9)  # ~2.7 pairs/h
    assert p.mode == "baseline"
    assert sorted(k for t, k in p.starts if t <= now) == sorted(k for k, _ in waiting)


def test_spare_packs_wait(params):
    """Plenty of stock: the cover charges now, the rest is planned later."""
    cfg = _cfg(params)
    now = 1_800_000_000.0
    waiting = [(f"W{i}", 20.0) for i in range(40)]
    st = StationState(now, 40, 4, [], waiting)
    p = plan_station(st, np.full(12, 1.0), cfg, pair_share=0.9)
    started_now = [k for t, k in p.starts if t <= now]
    assert 0 < len(started_now) < 40


def test_t2_starts_spares_by_need_probability(params):
    """T2: cover packs start now; a spare starts only once it is likely to be needed. With
    the cover at P90 + 1 pair, the next spare's chance within one charge is small, so at
    start thresholds of 0.3-0.7 only the cover charges."""
    from bg.scheduler.core import must_charge_now, need_prob, plan_station_t2

    cfg = _cfg(params)
    prof = np.full(12, 3.0)
    assert need_prob(prof, 2.0, 2, cfg) > need_prob(prof, 2.0, 8, cfg)
    now = 1_800_000_000.0
    st = StationState(now, 40, 4, [], [(f"W{i}", 20.0) for i in range(30)])
    cover_now = must_charge_now(st, prof, cfg, 0.9)[0]
    for start in (0.3, 0.5, 0.7):
        c = cfg.__class__(**{**cfg.__dict__, "t2_start": start, "t2_stop": start - 0.2})
        assert c.t2_stop < c.t2_start  # hysteresis: two thresholds
        assert len(plan_station_t2(st, prof, c, 0.9).starts) == len(cover_now)
    tiny = cfg.__class__(**{**cfg.__dict__, "t2_start": 1e-9, "t2_stop": 0.0})
    assert len(plan_station_t2(st, prof, tiny, 0.9).starts) > len(cover_now)


def test_live_drain_moves_arrival_earlier():
    """T1: a vehicle draining faster than its normal is expected sooner."""
    from bg.common.config import load_params
    from bg.forecast.model import FleetForecaster, ForecastParams

    fc = FleetForecaster(2, [0, 0], [0, 0], [24, 24], ForecastParams.from_params(load_params()))
    soc = np.array([90.0, 90.0])
    for i in range(1, 60):  # a normal day: 5 %/h for both
        soc = soc - 5.0 * 0.25
        fc.observe(i * 900.0, soc)
    for i in range(60, 70):  # today driver 1 drains at 15 %/h
        soc = soc - np.array([5.0, 15.0]) * 0.25
        fc.observe(i * 900.0, soc)
    habit, live, ratio = fc.arrivals(np.array([60.0, 60.0]))
    assert ratio[1] > 1.25 > ratio[0] * 0.9
    assert live[1] < habit[1]


def test_reserve_dial_and_booked_demand(params):
    """Session 8 (ADR 016): a lower cover quantile holds fewer packs; booked arrivals add
    to the cover one for one, without the forecast spread."""
    from dataclasses import replace
    from statistics import NormalDist

    from bg.scheduler.core import cover_packs

    cfg = _cfg(params)
    prof = np.full(6, 3.0)
    hi = cover_packs(prof, 3.0, 0.0, cfg)
    lo = cover_packs(prof, 3.0, 0.0, replace(cfg, z=NormalDist().inv_cdf(0.1), service_margin=0))
    assert lo < hi
    firm = np.zeros(6)
    firm[1] = 2.0
    assert cover_packs(prof, 3.0, 0.0, cfg, firm) == hi + 2
