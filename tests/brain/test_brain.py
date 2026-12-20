"""Unit tests for the brain rules (Session 10 side work). No simulator world is built."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from bg.brain.forecast import StationForecaster
from bg.brain.pipeline import FLAGS, BrainPolicy
from bg.brain.rules import (
    Costs,
    LowT,
    Tariff,
    cold_decision,
    drifted,
    heat_hold,
    hold_cost_per_hour,
    newsvendor_q,
    stale,
)
from bg.brain.shield import StationView, shield_station
from bg.common.config import load_params
from bg.ledger.estimator import EstimatorParams
from bg.sim.policies.base import ChargeCommand


@pytest.fixture(scope="module")
def params():
    return load_params()


def test_shield_adds_only_what_is_missing():
    st = StationView(full=2, soon=1, waiting=[(10, 80.0), (11, 30.0), (12, 60.0)], free_chargers=2)
    add = shield_station(st, need=5.0, planned=set(), full=98.0, c_rate=0.5, horizon_h=3.0)
    assert add == [10, 12]  # fullest first, limited by free chargers and the gap
    assert shield_station(st, 3.0, set(), 98.0, 0.5, 3.0) == []  # floor already met


def test_shield_counts_planned_packs_and_respects_horizon():
    st = StationView(full=0, soon=0, waiting=[(1, 20.0), (2, 90.0)], free_chargers=2)
    # pack 1 at 20 % needs 1.56 h at 0.5C: within 3 h; planned already -> counted, not re-added
    assert shield_station(st, 1.0, {1}, 98.0, 0.5, 3.0) == []
    # a 1-hour horizon cannot use pack 1
    assert shield_station(st, 2.0, set(), 98.0, 0.5, 1.0) == [2]


def test_newsvendor_q_rises_with_stockout_cost(params):
    ep = EstimatorParams.from_params(params)
    hold = hold_cost_per_hour(ep, 25.0, Costs())
    assert hold > 0
    lo = newsvendor_q(1.0, hold, 1.5)
    hi = newsvendor_q(1000.0, hold, 1.5)
    assert 0.5 <= lo < hi <= 0.995
    assert hold_cost_per_hour(ep, 40.0, Costs()) > hold  # hotter -> dearer to sit full


def test_cold_guard(params):
    lt = LowT(ea=float(params("aging.cycle_low_t.ea_j_per_mol")))
    assert lt.factor(5.0) > lt.factor(25.0)  # plating term grows when colder
    assert cold_decision(20.0, 30.0, lt) is None  # not cold
    assert cold_decision(8.0, 9.0, lt) == "HOLD_COLD"  # pack already cold
    assert cold_decision(8.0, 25.0, lt) == "CHARGE_WARM"


def test_heat_guard_and_fallback_triggers():
    assert heat_hold(38.0, 14.0) and not heat_hold(30.0, 14.0) and not heat_hold(38.0, 20.0)
    assert drifted([5, 6, 7], 4.0) and not drifted([5, 1, 7], 4.0)
    assert stale(120, 5.0) and not stale(30, 5.0) and not stale(120, 1.0)
    assert Tariff().price(3) == Tariff().price(15)  # flat by default


def test_conformal_band_covers_skewed_demand():
    rng = np.random.default_rng(0)
    fc = StationForecaster(1, days=7)
    for d in range(30):
        for h in range(24):
            k = int(rng.poisson(2.0) * (4 if rng.random() < 0.15 else 1))  # bursty
            for _ in range(k):
                fc.observe(0, d, h)
    fc.roll(30, 0)
    cov = fc.coverage()
    assert cov["cal"] >= cov["raw"] - 0.02
    assert abs(cov["cal"] - 0.9) < 0.06


class _Prop:
    def __init__(self):
        self.called = 0

    def plan_charging(self, world, now):
        self.called += 1
        return [ChargeCommand(1, 0.5, 100.0)]

    def stats(self):
        return {"x": 1}


def test_flags_off_is_exact_passthrough(params):
    p = _Prop()
    b = BrainPolicy(p, params)
    assert not any(b.b_flags.values()) and set(b.b_flags) == set(FLAGS)
    now = datetime(2027, 2, 1, tzinfo=UTC) + timedelta(hours=1)
    assert b.plan_charging(object(), now) == [ChargeCommand(1, 0.5, 100.0)]
    assert b.stats() == {"x": 1}  # proposer attributes stay reachable


def test_hours_until_used_and_fractile():
    from bg.brain.rules import Q_CAP, critical_fractile, hours_until_used

    r = np.array([2.0, 2.0, 0.0, 4.0])
    assert hours_until_used(r, 3.0, 12.0) == pytest.approx(1.5)
    assert hours_until_used(r, 6.0, 12.0) == pytest.approx(3.5)
    assert hours_until_used(r, 20.0, 12.0) == 12.0  # never reached: plan revised by then
    assert critical_fractile(60.0, 0.0) == 1.0  # free to hold: the cap binds
    assert newsvendor_q(60.0, 0.0, 5.0) == Q_CAP
    assert newsvendor_q(60.0, 1.0, 12.0) == pytest.approx(60 / 72)


def test_band_accepts_per_station_quantile():
    rng = np.random.default_rng(1)
    fc = StationForecaster(2, days=7, pool_min=10)
    for d in range(10):
        for h in range(24):
            for s in (0, 1):
                for _ in range(int(rng.poisson(3.0))):
                    fc.observe(s, d, h)
    fc.roll(10, 0)
    lo, hi = fc.band(0, 3, np.array([0.5, 0.99]), True)
    same = fc.band(0, 3, 0.5, True)
    assert lo == pytest.approx(same[0]) and hi > same[1]


def test_demand_scenarios_from_own_forecast_only():
    import inspect

    from bg.brain.forecast import sample_demand_scenarios

    rng = np.random.default_rng(2)
    fc = StationForecaster(3, days=7)
    for d in range(10):
        for h in range(24):
            for s in range(3):
                for _ in range(int(rng.poisson(1.0 + 2.0 * s))):
                    fc.observe(s, d, h)
    fc.roll(10, 0)
    x = sample_demand_scenarios(fc, [0, 2], 8, 6, 200, seed=1)
    assert x.shape == (2, 200, 6) and (x >= 0).all()
    assert x[1].mean() > x[0].mean()  # busier station, busier paths
    assert (x == sample_demand_scenarios(fc, [0, 2], 8, 6, 200, seed=1)).all()
    assert "world" not in inspect.signature(sample_demand_scenarios).parameters


def test_lost_demand_counts_only_with_flag(params):
    class W:
        class stations:
            n = 2

        start_ts = datetime(2027, 2, 1, tzinfo=UTC)
        tz = timedelta(hours=5, minutes=30)

        def local_hour(self, now):
            return ((now + self.tz).hour + (now + self.tz).minute / 60.0) % 24

    now = datetime(2027, 2, 1, 3, tzinfo=UTC)
    off = BrainPolicy(_Prop(), params)
    off.on_lost_demand(W(), 1, now, "failed", 1.0)
    assert off.b_fc is None
    on = BrainPolicy(_Prop(), params, {"lost_demand": True})
    on.on_lost_demand(W(), 1, now, "failed", 1.0)
    on.on_lost_demand(W(), 1, now, "partial", 0.4)
    assert on.b_fc.today[1].sum() == pytest.approx(1.4)
    assert on.b_codes["LOST_FAILED"] == 1 and on.b_codes["LOST_PARTIAL"] == 1


def test_rush_window_includes_charge_lead(params):
    b = BrainPolicy(_Prop(), params, {"rush_lock": True})
    fc = StationForecaster(2, days=7)
    for d in range(3):
        for h in range(6, 22):
            for _ in range(6 if h == 9 else 2):  # station 0: rush at 09:00; station 1 flat
                fc.observe(0, d, h)
                fc.observe(1, d, h) if h != 9 else None
            if h == 9:
                fc.observe(1, d, h)
                fc.observe(1, d, h)
    fc.roll(3, 0)
    b.b_fc = fc
    assert b._rush_window(7.5).tolist() == [True, False]  # 2 h before the rush
    assert b._rush_window(9.2).tolist() == [True, False]
    assert b._rush_window(10.1).tolist() == [False, False]
    assert b._rush_window(6.0).tolist() == [False, False]
