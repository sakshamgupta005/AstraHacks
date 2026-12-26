from dataclasses import replace

import numpy as np
import pytest

from bg.learn import follow_through
from bg.learn.follow_through import (
    Example,
    FollowThroughModel,
    OfferFeatures,
    evaluate_follow_through,
    examples_from_log,
)


def log_row(t, status, accepted):
    return {
        "kind": "lookahead",
        "t": t,
        "driver": 7,
        "hour": 12.0,
        "distance_km": 1.5,
        "eta_h": 2.0,
        "coins": 75,
        "segment": 0,
        "accepted": accepted,
        "follow_through": {"status": status},
    }


def test_labeling_uses_only_previous_replies_and_preserves_censoring():
    rows = [
        log_row(5, "swap_at_target", True),
        log_row(4, "no_swap_observed", True),
        log_row(3, "superseded", True),
        log_row(2, "declined", False),
        log_row(1, "pending", True),
    ]
    samples, counts = examples_from_log("delhi", rows)

    assert [row.target_swap for row in samples] == [False, False, True]
    assert [row.features.previous_offers for row in samples] == [1, 3, 4]
    assert [row.features.previous_accepts for row in samples] == [1, 2, 3]
    assert [row.driver for row in samples] == [("delhi", 7)] * 3
    assert counts == {
        status: 1
        for status in ("pending", "declined", "superseded", "no_swap_observed", "swap_at_target")
    }


def test_old_offer_history_is_usable_but_old_offers_receive_no_label():
    old = log_row(1, "swap_at_target", True)
    del old["follow_through"]
    missing = log_row(2, "swap_elsewhere", True)
    del missing["distance_km"]
    samples, counts = examples_from_log("v2", [old, missing, log_row(3, "declined", False)])

    assert len(samples) == 1
    assert samples[0].features.previous_accepts == 2
    assert counts == {"legacy": 1, "swap_elsewhere": 1, "missing_distance": 1, "declined": 1}


def test_held_out_driver_rows_are_disjoint_and_reliability_accounts_for_each_offer(monkeypatch):
    base = OfferFeatures(1.0, 100, 9.0, 1.0, 0, 0, 0)
    examples = [
        Example(
            (run, driver),
            replace(base, distance_km=1.0 + offset + driver, coins=50 + 100 * success),
            success,
        )
        for run, offset in (("run_1", 0), ("run_2", 10))
        for driver in range(10)
        for success in (False, True)
    ]
    fitted = []
    predicted = []

    class TrackingModel(FollowThroughModel):
        def __init__(self, training, **kwargs):
            fitted.extend(row.features.distance_km for row in training)
            super().__init__(training, **kwargs)

        def predict(self, features):
            predicted.extend(feature.distance_km for feature in features)
            return super().predict(features)

    monkeypatch.setattr(follow_through, "FollowThroughModel", TrackingModel)
    report = evaluate_follow_through(examples)

    assert set(fitted).isdisjoint(predicted)
    assert len(set(fitted)) == report["train_drivers"] == 15
    assert len(fitted) == report["train_offers"] == 30
    assert report["held_out_drivers"] == 5 and report["held_out_offers"] == 10
    assert report["held_out_target_swaps"] == 5
    assert report["calibration"] == "grouped_sigmoid"
    for strategy in ("model", "training_rate_baseline"):
        assert sum(bin_["count"] for bin_ in report[strategy]["reliability"]) == 10
    assert report["model"]["brier"] < report["training_rate_baseline"]["brier"]


def test_predicts_probabilities_for_offers_with_no_live_driver_history():
    unpaid = OfferFeatures(1.0, 30, 9.0, 1.0, 0, 0, 0)
    paid = replace(unpaid, coins=180)
    samples = [
        Example(("delhi", driver), f, success)
        for driver in range(8)
        for f, success in ((unpaid, False), (paid, True))
    ]
    model = FollowThroughModel(samples)

    low, high = model.predict([unpaid, paid])
    assert 0.0 < low < high < 1.0
    np.testing.assert_array_equal(model.predict([]), [])
    with pytest.raises(ValueError, match="at least two drivers"):
        evaluate_follow_through(samples[:2])


def test_probability_fit_handles_too_few_driver_groups_to_calibrate():
    unpaid = OfferFeatures(1.0, 30, 9.0, 1.0, 0, 0, 0)
    paid = replace(unpaid, coins=180)
    model = FollowThroughModel(
        [Example(("delhi", 0), unpaid, False), Example(("delhi", 0), paid, True)]
    )

    assert model.calibration == "none"
    assert model.predict([unpaid])[0] < model.predict([paid])[0]


def test_observed_target_arrivals_can_be_scored_independently_of_swaps():
    rows = []
    for driver in range(16):
        for status in ("no_swap_observed", "swap_elsewhere", "declined", "swap_at_target"):
            row = log_row(len(rows), status, status != "declined")
            row["driver"] = driver
            if status in ("no_swap_observed", "swap_elsewhere"):
                row["follow_through"]["target_arrival_at"] = row["t"]
            rows.append(row)
    samples, _ = examples_from_log("smoke", rows)
    swaps = evaluate_follow_through(samples)
    visits = evaluate_follow_through(samples, outcome="visit")
    assert visits["held_out_offers"] == swaps["held_out_offers"] == 16
    assert visits["held_out_target_visits"] == 12
    assert swaps["held_out_target_swaps"] == 4
    assert visits["training_rate_baseline"]["reliability"][0]["observed_fraction"] == 0.75
    assert swaps["training_rate_baseline"]["reliability"][0]["observed_fraction"] == 0.25
