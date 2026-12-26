import numpy as np
import pytest

from bg.learn.fraud import radar, score


def test_repeated_alerts_count_one_shop_but_each_review_day():
    flags = {(0, 0): {"ghost", "two_places"}, (0, 1): {"ghost"}, (1, 1): {"ghost"}}
    incidents = [{"station": 1, "day": 0}, {"station": 1, "day": 0}]
    panel = {(s, d) for s in range(3) for d in range(2)}
    result = score(flags, incidents, observed_days=panel, review_rupees=25)
    assert result["honest_shops"] == 2
    assert result["flagged_per_100_honest_shops"] == 50
    assert result["false_alert_days"] == 3
    assert result["false_alert_review_rupees"] == 75
    assert result["missed_days"] == 1
    assert result["planted"] == 1


def test_radar_scores_planted_undercharge_and_wrong_station():
    records = np.array(
        [
            [0, 0, 0, 0, 20, 99, 0, 1],
            [60, 0, 0, 1, 20, 20, 0, 1],
            *[[120, 0, driver, 2, 20, 70, 0, 1] for driver in range(1, 4)],
            [150, 0, 4, 3, 20, 70, 1, 1],
        ]
    )
    flags = radar(records, np.array([28.0, 28.1, 28.2, 28.3]), np.zeros(4), 98)
    assert flags == {(1, 0): {"ghost", "two_places"}, (2, 0): {"under_charged"}}
    incidents = [{"station": 1, "day": 0}, {"station": 2, "day": 0}]
    report = score(flags, incidents, observed_days={(s, 0) for s in range(4)})
    assert report["precision"] == report["recall"] == 1
    assert report["flagged_per_100_honest_shops"] == 0
    assert report["false_alert_review_rupees"] is None


def test_unknown_denominators_and_out_of_panel_records():
    incidents = [{"station": 1, "day": 0}]
    assert score({}, incidents, observed_days={(1, 0)})["flagged_per_100_honest_shops"] is None
    with pytest.raises(ValueError, match="cover"):
        score({}, incidents, observed_days={(0, 0)})
    with pytest.raises(ValueError, match="nonnegative"):
        score({}, [], observed_days={(0, 0)}, review_rupees=-1)


def test_quiet_panel_does_not_imply_zero_precision_or_recall():
    result = score({}, [], observed_days={(0, 1)})
    assert result["precision"] is None
    assert result["recall"] is None
    assert result["flagged_per_100_honest_shops"] == 0
