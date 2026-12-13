from __future__ import annotations

import numpy as np
import pytest

from bg.common.weather import Weather
from bg.sim import battery_physics as phys
from bg.sim.aging_truth import (
    BUCKET_CHARGER,
    BUCKET_ROAD,
    BUCKET_SHELF,
    AgingParams,
    AgingTruth,
    calendar_rate,
)


@pytest.fixture(scope="module")
def spec(params):
    return phys.PackSpec.from_params(params)


def test_discharge_keeps_soc_in_range(spec):
    soc = np.array([0.0, 5.0, 50.0, 100.0])
    out = phys.discharge(soc, np.array([0.0, 1e6, 100.0, -1e6]), spec)
    assert np.all((out >= 0) & (out <= 100))
    assert out[1] == 0.0 and out[3] == 100.0
    assert out[2] < 50.0


def test_charge_step_keeps_soc_in_range_and_stops_at_target(spec):
    soc = np.array([0.0, 50.0, 99.9, 100.0, 80.0])
    target = np.array([100.0, 100.0, 100.0, 100.0, 80.0])
    c = np.full(5, 0.5)
    for _ in range(2000):  # 2000 x 60 s, long enough to finish
        soc, cur, energy = phys.charge_step(soc, c, target, 60.0, spec, 0.95, 90, 0.15)
        assert np.all((soc >= 0) & (soc <= 100))
        assert np.all(cur <= 0)  # charging current is negative
        assert np.all(energy >= 0)
    assert np.allclose(soc, target)
    assert cur[4] == 0.0  # already at target -> no current


def test_charge_rate_tapers_near_full(spec):
    low, _, _ = phys.charge_step(
        np.array([50.0]), np.array([0.5]), np.array([100.0]), 60, spec, 0.95, 90, 0.15
    )
    high, _, _ = phys.charge_step(
        np.array([95.0]), np.array([0.5]), np.array([100.0]), 60, spec, 0.95, 90, 0.15
    )
    assert (high - 95.0)[0] < (low - 50.0)[0]


@pytest.mark.parametrize("start,env", [(45.0, 30.0), (15.0, 30.0)])
def test_temperature_relaxes_toward_environment(spec, start, env):
    t = np.array([start])
    prev_gap = abs(start - env)
    for _ in range(50):
        t = phys.relax_temperature(t, np.array([env]), np.array([0.0]), 300.0, spec)
        gap = abs(t[0] - env)
        assert gap < prev_gap  # moves toward env every step
        assert (t[0] - env) * (start - env) >= 0  # never overshoots
        prev_gap = gap
    assert prev_gap < 1.0


def test_heat_raises_equilibrium(spec):
    t = np.array([30.0])
    for _ in range(200):
        t = phys.relax_temperature(t, np.array([30.0]), np.array([50.0]), 300.0, spec)
    assert t[0] > 35.0  # 50 W into a 22 kJ/K pack with tau 1.5 h -> ~ +12 C


def test_voltage_drops_under_load(spec):
    soc = np.array([60.0, 60.0])
    v = phys.terminal_voltage(soc, np.array([0.0, 40.0]), spec)
    assert v[1] < v[0]
    assert 40 < v[0] < 60


def test_calendar_ageing_hotter_and_fuller_is_faster(params):
    ap = AgingParams.from_params(params)
    k = calendar_rate(np.array([25.0, 40.0, 25.0]), np.array([100.0, 100.0, 20.0]), ap)
    assert k[1] > k[0] > k[2]
    assert np.isclose(k[0], ap.cal_k_ref)


def test_truth_books_wear_to_buckets(params):
    ap = AgingParams.from_params(params)
    truth = AgingTruth(ap, np.zeros(3), np.zeros(3))
    bucket = np.array([BUCKET_ROAD, BUCKET_CHARGER, BUCKET_SHELF])
    for _ in range(100):
        truth.step(
            np.full(3, 35.0),
            np.array([50.0, 60.0, 100.0]),
            np.array([30.0, -25.0, 0.0]),
            bucket,
            600.0,
            50.0,
        )
    cal, cyc = truth.cal_by_bucket, truth.cyc_by_bucket
    assert cyc[BUCKET_ROAD, 0] > 0 and cyc[BUCKET_CHARGER, 1] > 0
    assert cyc[:, 2].sum() == 0  # shelf pack has no current -> no cycle wear
    assert cal[BUCKET_SHELF, 2] > 0
    assert np.allclose(truth.total_loss, cal.sum(0) + cyc.sum(0))


def test_sqrt_time_calendar_law(params):
    """Equivalent-time integration reproduces Q = k * sqrt(t) at constant conditions."""
    ap = AgingParams.from_params(params)
    truth = AgingTruth(ap, np.zeros(1), np.zeros(1))
    for _ in range(365):
        truth.step(
            np.array([25.0]),
            np.array([100.0]),
            np.array([0.0]),
            np.array([BUCKET_SHELF]),
            86400.0,
            50.0,
        )
    assert np.isclose(truth.total_loss[0], ap.cal_k_ref * np.sqrt(365), rtol=1e-6)


def test_weather_daily_cycle(params):
    from datetime import UTC, datetime

    w = Weather(params, 5.5, anomalies=False)
    afternoon = w.ambient_c(datetime(2026, 5, 15, 9, 30, tzinfo=UTC))  # 15:00 IST
    night = w.ambient_c(datetime(2026, 5, 14, 21, 30, tzinfo=UTC))  # 03:00 IST
    assert np.isclose(afternoon, params("weather.monthly_max_c")[4])
    assert np.isclose(night, params("weather.monthly_min_c")[4])
