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
    anode_ocp_at_soc,
    calendar_rate,
    cycle_rates,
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


def test_schimpe_reference_points(params):
    """Checks against numbers printed in Schimpe et al. 2018 (JES 165 A181)."""
    ap = AgingParams.from_params(params)
    # Ua(SOC 50 %) = 0.123 V (Table IV); with it, k_Cal(25 degC, 50 %) = k_ref (1 + k0)
    assert anode_ocp_at_soc(50.0, ap) == pytest.approx(0.123, abs=5e-4)
    assert calendar_rate(25.0, 50.0, ap) == pytest.approx(ap.cal_k_ref * (1 + ap.k0), rel=5e-3)
    # Arrhenius: 45 vs 25 degC at equal SOC is ~1.69x, not "doubles every 10 degC"
    assert calendar_rate(45.0, 50.0, ap) / calendar_rate(25.0, 50.0, ap) == pytest.approx(
        1.686, abs=0.005
    )
    # Low-temperature terms grow when colder (sign flip in Eq. 16 and 21)
    _, lt_cold, hs_cold = cycle_rates(5.0, 95.0, 3.0, ap)
    _, lt_warm, hs_warm = cycle_rates(35.0, 95.0, 3.0, ap)
    assert lt_cold > lt_warm and hs_cold > hs_warm
    # High-SOC term only above SOC_Ref = 82 %
    assert cycle_rates(5.0, 80.0, 3.0, ap)[2] == 0.0


def _truth(ap, n, age_h=0.0, phi=0.0):
    z = np.zeros(n)
    return AgingTruth(ap, z, z, np.full(n, age_h), np.full(n, phi), np.full(n, phi / 2))


def test_truth_books_wear_to_buckets(params):
    ap = AgingParams.from_params(params)
    truth = _truth(ap, 3)
    bucket = np.array([BUCKET_ROAD, BUCKET_CHARGER, BUCKET_SHELF])
    for _ in range(100):
        truth.step(
            np.full(3, 35.0),
            np.array([50.0, 60.0, 100.0]),
            np.array([30.0, -25.0, 0.0]),
            bucket,
            600.0,
        )
    cal, cyc = truth.cal_by_bucket, truth.cyc_by_bucket
    assert cyc[BUCKET_ROAD, 0] > 0 and cyc[BUCKET_CHARGER, 1] > 0
    assert cyc[:, 2].sum() == 0  # shelf pack has no current -> no cycle wear
    assert cal[BUCKET_SHELF, 2] > 0
    assert np.allclose(truth.total_loss, cal.sum(0) + cyc.sum(0))


def test_rate_based_integration_matches_closed_form(params):
    """Eq. 24 at constant conditions reproduces Eq. 23: Q = k sqrt(t) + k_HT sqrt(Q_tot)."""
    ap = AgingParams.from_params(params)
    truth = _truth(ap, 2)
    i_pack = 0.5 * 3.0 * ap.cells_parallel  # 0.5C discharge, per cell 1.5 A
    for _ in range(365):
        truth.step(
            np.array([25.0, 25.0]),
            np.array([100.0, 50.0]),
            np.array([0.0, i_pack]),
            np.array([BUCKET_SHELF, BUCKET_ROAD]),
            86400.0,
        )
    t_h = 365 * 24.0
    assert truth.total_loss[0] == pytest.approx(100 * calendar_rate(25.0, 100.0, ap) * np.sqrt(t_h))
    q_tot = 1.5 * t_h  # Ah per cell
    kht = cycle_rates(25.0, 50.0, 0.0, ap)[0]
    expect = 100 * (calendar_rate(25.0, 50.0, ap) * np.sqrt(t_h) + kht * np.sqrt(q_tot))
    assert truth.total_loss[1] == pytest.approx(expect)


def test_pack_current_is_split_over_parallel_cells(params):
    """Same per-cell current -> same wear, whatever the pack's parallel count (ADR 005)."""
    from dataclasses import replace

    ap = AgingParams.from_params(params)
    ap2 = replace(ap, cells_parallel=2 * ap.cells_parallel)
    a, b = _truth(ap, 1, 1000.0, 500.0), _truth(ap2, 1, 1000.0, 500.0)
    for t, i in ((a, 20.0), (b, 40.0)):
        t.step(np.array([30.0]), np.array([60.0]), np.array([-i]), np.array([1]), 3600.0)
    assert a.total_loss[0] == pytest.approx(b.total_loss[0])


def test_weather_daily_cycle(params):
    from datetime import UTC, datetime

    w = Weather(params, 5.5, anomalies=False)
    afternoon = w.ambient_c(datetime(2026, 5, 15, 9, 30, tzinfo=UTC))  # 15:00 IST
    night = w.ambient_c(datetime(2026, 5, 14, 21, 30, tzinfo=UTC))  # 03:00 IST
    assert np.isclose(afternoon, params("weather.monthly_max_c")[4])
    assert np.isclose(night, params("weather.monthly_min_c")[4])
