import numpy as np
import pytest

from bg.brain.forecast import StationForecaster
from bg.learn.station_forecast import _features, _score, _station_rush, evaluate_station_forecast


def test_station_features_use_only_completed_hours():
    counts = np.arange(2 * 192, dtype=float).reshape(2, 192)
    features, last_week, seasonal = _features(counts, first_weekday=6, first_hour=20)
    poisoned = counts.copy()
    poisoned[:, 170:] += 10_000
    changed, changed_last_week, changed_seasonal = _features(
        poisoned, first_weekday=6, first_hour=20
    )

    np.testing.assert_array_equal(features[:, :3], changed[:, :3])
    np.testing.assert_array_equal(last_week[:, :3], changed_last_week[:, :3])
    np.testing.assert_array_equal(seasonal[:, :3], changed_seasonal[:, :3])
    assert features[0, 3, 3] != changed[0, 3, 3]
    assert features[0, 0, 1] == 20
    assert features[0, 4, 1] == 0
    assert features[0, 4, 2] == 0  # local Monday after the Sunday midnight rollover
    assert features[0, 0, -2] == counts[0, 165:168].mean()


def test_seasonal_comparator_matches_the_live_forecasters_point():
    counts = (np.arange(2 * 180, dtype=float).reshape(2, 180) % 17) + 1
    _, _, seasonal = _features(counts, first_weekday=6, first_hour=20)
    live = StationForecaster(n_st=2)
    for hour, station_counts in enumerate(counts.T, start=20):
        day, local_hour = divmod(hour, 24)
        live.roll(day, local_hour)
        if hour >= 188:
            np.testing.assert_allclose(seasonal[:, hour - 188], live.point(local_hour))
        for station, observed in enumerate(station_counts):
            live.observe(station, day, local_hour, observed)


def test_score_uses_calibrated_ranks_and_rush_hours():
    metrics = _score(
        actual=np.array([[7.0, 21.0]]),
        point=np.array([[3.0, 12.0]]),
        calibration_errors=np.arange(-9, 10),
        rush=np.array([False, True]),
    )
    assert metrics == {
        "mae": 6.5,
        "rush_mae": 9.0,
        "coverage_p10_p90": 0.5,
        "mean_interval_width": 13.5,
    }


def test_full_backtest_compares_all_models_on_identical_hours():
    hours = np.arange(288)
    day, local_hour = divmod(hours, 24)
    pack_counts = np.stack((2 + day + 4 * (local_hour == 8), 4 + 2 * day + 7 * (local_hour == 8)))

    report = evaluate_station_forecast(
        pack_counts, train_until=240, calibration_until=264, first_weekday=0, rush_hours=[8]
    )
    assert report["fit_station_hours"] == 144
    assert report["calibration_station_hours"] == 48
    assert report["test_station_hours"] == 48
    assert report["test_rush_station_hours"] == 2
    assert report["models"]["last_week"]["mae"] == 10.5
    assert report["models"]["last_week"]["rush_mae"] == 10.5
    assert report["models"]["seasonal_naive"]["mae"] == 6.0
    assert report["models"]["seasonal_naive"]["coverage_p10_p90"] == 1.0
    assert report["models"]["tweedie"]["mae"] >= 0.0
    assert 0.0 <= report["models"]["tweedie"]["coverage_p10_p90"] <= 1.0


def test_too_little_calibration_data_cannot_produce_a_finite_interval():
    with pytest.raises(ValueError, match="at least nine calibration station-hours"):
        evaluate_station_forecast(
            np.ones((1, 190)),
            train_until=180,
            calibration_until=185,
            first_weekday=0,
            rush_hours=[8],
        )


def test_station_rush_uses_only_completed_local_days():
    # Start at 06:00. The first partial day must be excluded.
    counts = np.zeros((3, 18 + 8 * 24))
    counts[:, :18] = 500
    counts[:2, 18:] = 1
    counts[0, 18 + 8 :: 24] = 6
    counts[1, 18 + 19 :: 24] = 6
    start = 18 + 7 * 24
    counts[:, start + 3] = 1000
    mask = _station_rush(counts, 6, start, 1.5)
    assert np.argwhere(mask).tolist() == [[0, 8], [1, 19]]
