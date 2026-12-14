from __future__ import annotations

import numpy as np
import pytest

from bg.forecast.model import (
    DriverIntent,
    FleetForecaster,
    ForecastParams,
    habit_rate,
    live_expected,
    window_weights,
)


@pytest.fixture(scope="module")
def fp(params):
    return ForecastParams.from_params(params)


def test_window_is_cut_at_closing_and_wraps():
    w = window_weights(20.5, 4.0, close_h=22.0, open_h=8.0)
    assert w.sum() == pytest.approx(1.5) and w[20] == 0.5 and w[21] == 1.0
    w24 = window_weights(22.0, 4.0, close_h=24.0, open_h=0.0)  # 24-hour station, wraps
    assert w24.sum() == pytest.approx(4.0) and w24[0] == 1.0 and w24[1] == 1.0


def test_habit_weights_recent_days_more(fp):
    counts = np.zeros((1, 2, 24))
    counts[0, 0, 9] = 0.0  # older day
    counts[0, 1, 9] = 10.0  # yesterday
    r = habit_rate(counts, fp)
    assert 5.0 < r[0, 9] < 10.0


def test_live_signal_counts_vehicles_about_to_swap(fp):
    soc = np.array([25.0, 90.0, 25.0])
    drain = np.array([10.0, 10.0, 10.0])  # %/h
    swap = np.array([20.0, 20.0, 20.0])
    active = np.array([True, True, False])
    per_st, per_drv = live_expected(soc, drain, swap, np.array([0, 0, 1]), active, 1.0, 2, fp)
    assert per_drv[0] > 0.85 and per_drv[1] < 0.01 and per_drv[2] == 0.0
    assert per_st[0] == pytest.approx(per_drv[0] + per_drv[1])


def test_driver_intent_adds_a_swap_and_replaces_that_drivers_live_part(fp):
    fc = FleetForecaster(2, np.array([0, 1]), np.array([8.0, 8.0]), np.array([22.0, 22.0]), fp)
    fc.observe(0.0, np.array([50.0, 50.0]))
    fc.observe(600.0, np.array([25.0, 49.0]))  # driver 0 drains fast, will swap soon
    base = fc.predict(12.0, 1.0, np.array([25.0, 49.0]))
    with_intent = fc.predict(
        12.0, 1.0, np.array([25.0, 49.0]), intents=[DriverIntent(1, 0.5, driver=0)]
    )
    assert with_intent["live"][0] < base["live"][0]  # driver 0 no longer counted at 0
    assert with_intent["p50"][1] == pytest.approx(base["p50"][1] + fp.intent_prob)
    outside = fc.predict(12.0, 1.0, np.array([25.0, 49.0]), intents=[DriverIntent(1, 3.0)])
    assert outside["p50"][1] == pytest.approx(base["p50"][1])


def test_p90_is_above_p50(fp):
    fc = FleetForecaster(1, np.array([0]), np.array([8.0]), np.array([22.0]), fp)
    for day in range(3):
        for _ in range(5):
            fc.on_swap(0, 0, 20.0, 10.5, day)
    fc.roll(3)
    f = fc.predict(10.0, 1.0, None, live=False)
    assert f["naive"][0] == pytest.approx(5.0) and f["p90"][0] > f["p50"][0] > 0


def test_station_plan_open_plugs_up_to_need_and_holds_the_rest(params):
    from datetime import UTC, datetime

    from bg.forecast.plan import plan_station

    now = datetime(2026, 5, 3, 6, 30, tzinfo=UTC)  # 12:00 IST
    packs = [
        {"battery_id": f"B{i}", "soc_pct": s, "state": "ON_SHELF"}
        for i, s in enumerate([100.0, 30.0, 50.0, 20.0, 40.0])
    ]
    out = plan_station(packs, 3, 3, 10, now, 12.0, 8.0, 22.0, params)
    act = {r["battery_id"]: r["action"] for r in out}
    assert act["B0"] == "HAND_OUT"
    assert [b for b, a in act.items() if a == "PLUG_IN"] == ["B2", "B4"]  # highest SoC first
    assert act["B1"] == act["B3"] == "HOLD"
    assert all(r["reason"] for r in out)


def test_station_plan_closed_starts_just_in_time_for_opening(params):
    from datetime import UTC, datetime

    from bg.forecast.plan import plan_station

    now = datetime(2026, 5, 3, 17, 30, tzinfo=UTC)  # 23:00 IST, closed
    packs = [
        {"battery_id": "C", "soc_pct": 60.0, "state": "CHARGING"},
        {"battery_id": "W1", "soc_pct": 30.0, "state": "ON_SHELF"},
        {"battery_id": "W2", "soc_pct": 20.0, "state": "ON_SHELF"},
    ]
    out = {r["battery_id"]: r for r in plan_station(packs, 9, 2, 4, now, 23.0, 8.0, 22.0, params)}
    assert out["C"]["action"] == "PAUSE"  # resumes later, full just before opening
    assert out["W1"]["action"] == "PLUG_IN" and out["W1"]["at"] > now.isoformat()
    assert out["W2"]["action"] == "HOLD"  # not needed for opening
