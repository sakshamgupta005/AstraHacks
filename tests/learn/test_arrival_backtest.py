import json

import numpy as np

from bg.learn.arrival_backtest import (
    NOT_TODAY,
    WINDOWS,
    ArrivalTimingModel,
    _score,
    evaluate_arrivals,
    prepare_arrivals,
)


def test_keeps_long_waits_and_only_labels_full_local_day_observations():
    checks = np.array(
        [
            [0, 0, 13.5, 0.7],  # swap later today, over 12 hours away
            [2, 1, float("inf"), float("inf")],  # never swaps during the day
            [17, 0, 4, 0.4],  # swap just after midnight
            [20, 1, 1, 0.3],  # run ends before this local day ends
        ]
    )
    swaps = np.array([[13.5, 0, 3], [18.5, 0, 2]])

    rows = prepare_arrivals(
        checks, swaps, np.array([1, 2]), first_local_hour=6, observed_until_h=40
    )

    assert rows.issue_h.tolist() == [0, 2, 17]
    assert rows.labels.tolist() == [4, NOT_TODAY, NOT_TODAY]
    assert rows.within_four_hours.tolist() == [False, False, True]
    assert rows.live_classes.tolist() == [1, NOT_TODAY, 0]
    assert rows.actual_stations.tolist() == [3, -1, -1]


def test_top_stations_and_recency_use_only_visits_before_a_check():
    checks = np.array([[3, 0, 1, 1], [5, 0, 1, 1], [7, 0, 1, 1]])
    swaps = np.array([[1, 0, 5], [3, 0, 4], [6, 0, 3], [8, 0, 5]])

    rows = prepare_arrivals(checks, swaps, np.array([7]), first_local_hour=0, observed_until_h=24)

    assert rows.top_stations.tolist() == [[5, 7, -1], [5, 4, 7], [5, 4, 3]]
    assert rows.actual_stations.tolist() == [3, 3, 5]
    assert rows.labels.tolist() == [3, 2, 2]


def test_backtest_embargoes_future_labels_and_reports_false_imminent_calls():
    checks = np.array(
        [
            [1, 0, 1, 0.5],
            [4, 0, 1, 0.5],
            [5, 1, 10, float("inf")],
            [25, 0, 14, 0.3],
            [50, 0, 0.5, 0.3],
            [51, 1, 12, 0.4],
        ]
    )
    swaps = np.array([[1.5, 0, 1], [37, 0, 2], [50.3, 0, 1]])
    rows = prepare_arrivals(
        checks, swaps, np.array([1, 2]), first_local_hour=0, observed_until_h=72
    )

    report = evaluate_arrivals(rows, held_out_from_h=40, busy_days=[2])

    assert report["train_checks"] == 3
    assert report["test_checks"] == 2
    assert report["dropped_across_split"] == 1
    assert report["live_drain"]["false_imminent_calls"] == 1
    assert report["station_history_top3_hits"] == report["station_history_top3_count"] == 1
    assert sum(row["count"] for row in report["model"]["imminent_calibration"]) == 2
    assert report["busy_days"]["checks"] == 2
    assert report["busy_days"]["live_drain"]["false_imminent_calls"] == 1


def test_timing_model_produces_all_windows_when_some_have_no_training_examples():
    features = np.array([[0.0], [1.0], [2.0], [3.0]])
    model = ArrivalTimingModel(features, np.array([0, 0, NOT_TODAY, NOT_TODAY]))

    probability = model.predict(features)

    assert probability.shape == (4, 6)
    np.testing.assert_allclose(probability.sum(axis=1), 1.0)
    np.testing.assert_allclose(probability[:, 1:5], 0.0)


def test_call_rates_exclude_unrelated_checks_and_handle_no_calls():
    labels = np.array([0, 4, NOT_TODAY, 2])
    within_four = np.array([True, False, False, True])
    predictions = np.eye(len(WINDOWS))[[0, 1, NOT_TODAY, 2]]
    scores = _score(labels, within_four, predictions)
    assert scores["false_imminent_per_call"] == 0.5
    assert scores["false_imminent_per_check"] == 0.25
    assert scores["correct_no_today_per_call"] == 1.0

    no_calls = _score(labels, within_four, np.full_like(predictions, 1 / len(WINDOWS)))
    assert no_calls["false_imminent_per_call"] is None
    assert no_calls["correct_no_today_per_call"] is None
    json.dumps(no_calls, allow_nan=False)


def test_station_only_backtest_counts_each_timestamp_once(tmp_path, monkeypatch, capsys):
    import sys

    from scripts.learn.arrival_backtest import main

    (tmp_path / "meta.json").write_text(json.dumps({"days": 2}))
    np.savez(
        tmp_path / "bots.npz",
        start=0,
        tz_s=0,
        home=[4, 6],
        visits=np.array([[0, 0, 1], [3600, 0, 3], [3600, 0, 3], [7200, 0, 3], [86400, 0, 4]]),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["arrival_backtest", str(tmp_path), "--held-out-from-hour", "1", "--station-only"],
    )
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["same_day_next_swaps"] == 1
    assert report["home_hits"] == 0
    assert report["top1_hits"] == report["top3_hits"] == 1


def test_timing_recall_exposes_silence_and_keeps_the_midnight_grace_period():
    labels = np.array([0, 1, NOT_TODAY, 3])
    within_four = np.ones(4, dtype=bool)
    calls = np.eye(len(WINDOWS))[[0, 3, 0, 0]]
    report = _score(labels, within_four, calls)
    assert report["false_imminent_calls"] == 0
    assert report["same_day_under_1h"] == 2
    assert report["missed_same_day_under_1h"] == 1
    assert report["same_day_under_1h_recall"] == 0.5
    silent = _score(labels, within_four, np.eye(len(WINDOWS))[[2] * 4])
    assert silent["same_day_under_1h_recall"] == 0
    assert silent["false_imminent_per_call"] is None
    assert _score(labels[2:], within_four[2:], calls[2:])["same_day_under_1h_recall"] is None
