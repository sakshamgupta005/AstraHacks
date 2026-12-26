"""Predict next-swap timing from logged checks and prior completed swaps."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from math import tau

import lightgbm as lgb
import numpy as np

from bg.learn.forecasts import LGB

WINDOWS = ("under_30m", "30m_to_1h", "1h_to_2h", "2h_to_4h", "4h_or_more", "not_today")
BREAKPOINTS_H = np.array([0.5, 1.0, 2.0, 4.0])
NOT_TODAY = len(WINDOWS) - 1


@dataclass(frozen=True, slots=True)
class ArrivalRows:
    features: np.ndarray
    issue_h: np.ndarray
    driver_ids: np.ndarray
    local_day: np.ndarray
    observed_through_h: np.ndarray
    labels: np.ndarray
    within_four_hours: np.ndarray
    live_classes: np.ndarray
    actual_stations: np.ndarray
    top_stations: np.ndarray  # -1 marks a position without a registered or previously used station


def _time_features(etas: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    usable = np.isfinite(etas) & (etas >= 0)
    return np.log1p(np.where(usable, etas, 0.0)), usable


def _window(etas: np.ndarray, hours_left: np.ndarray) -> np.ndarray:
    today = np.isfinite(etas) & (etas >= 0) & (etas < hours_left)
    return np.where(today, np.searchsorted(BREAKPOINTS_H, etas, side="right"), NOT_TODAY)


def arrival_features(
    habit_eta_h: np.ndarray,
    live_eta_h: np.ndarray,
    local_hour: np.ndarray,
    previous_swaps: np.ndarray,
    hours_since_swap: np.ndarray,
) -> np.ndarray:
    """Use only information already available when issuing a next-swap forecast."""
    habit, has_habit = _time_features(habit_eta_h)
    live, has_live = _time_features(live_eta_h)
    angles = local_hour * tau / 24.0
    return np.column_stack(
        (
            habit,
            has_habit,
            live,
            has_live,
            np.sin(angles),
            np.cos(angles),
            24.0 - local_hour,
            np.log1p(previous_swaps),
            np.log1p(hours_since_swap),
        )
    )


def prepare_arrivals(
    checks: np.ndarray,
    swaps: np.ndarray,
    home: np.ndarray,
    *,
    first_local_hour: float,
    observed_until_h: float,
) -> ArrivalRows:
    """Prepare logged elapsed-hour checks [hour, driver, habit ETA, live ETA].

    Swap rows are [elapsed hour, driver, station]. Histories use swaps strictly before
    the check. Labels use the first completed swap strictly after it. The local date
    and the next four hours must both be observed to avoid treating a truncated log
    as a no-swap event. Only logged checks contribute to this evaluation cohort.
    """
    checks = np.asarray(checks, dtype=float)
    swaps = np.asarray(swaps, dtype=float)
    home = np.asarray(home, dtype=int)
    if checks.ndim != 2 or checks.shape[1] != 4 or swaps.ndim != 2 or swaps.shape[1] != 3:
        raise ValueError("expected four columns per check and three columns per swap")
    if not np.isfinite(observed_until_h) or not 0 <= first_local_hour < 24:
        raise ValueError("need valid local start and observation end hours")
    if not np.isfinite(checks[:, :2]).all() or not np.isfinite(swaps).all():
        raise ValueError("check timestamps, driver IDs and swap rows must be finite")
    issue = checks[:, 0]
    hour = (first_local_hour + issue) % 24.0
    hours_left = 24.0 - hour
    label_end = issue + np.maximum(hours_left, 4.0)
    complete = (issue >= 0) & (label_end <= observed_until_h)
    checks, hour, hours_left, label_end = (
        checks[complete],
        hour[complete],
        hours_left[complete],
        label_end[complete],
    )
    issue = checks[:, 0]
    drivers = checks[:, 1].astype(int)
    if (drivers < 0).any() or (drivers >= len(home)).any() or (drivers != checks[:, 1]).any():
        raise ValueError("check driver ID must resolve to a registered driver")
    swaps = swaps[(swaps[:, 0] >= 0) & (swaps[:, 0] <= observed_until_h)]
    swaps = swaps[np.lexsort((swaps[:, 0], swaps[:, 1]))]
    swap_ids = swaps[:, 1]
    actual_eta = np.full(len(checks), np.inf)
    actual_station = np.full(len(checks), -1, dtype=int)
    top = np.full((len(checks), 3), -1, dtype=int)
    earlier_swaps = np.zeros(len(checks), dtype=int)
    past_hours = np.zeros(len(checks))
    order = np.argsort(drivers, kind="stable")
    driver_order = drivers[order]
    for driver in np.unique(driver_order):
        rows = order[
            np.searchsorted(driver_order, driver, "left") : np.searchsorted(
                driver_order, driver, "right"
            )
        ]
        visits = swaps[
            np.searchsorted(swap_ids, driver, "left") : np.searchsorted(swap_ids, driver, "right")
        ]
        times = visits[:, 0]
        issued_at = issue[rows]
        next_visit = np.searchsorted(times, issued_at, side="right")
        available = next_visit < len(visits)
        actual_eta[rows[available]] = times[next_visit[available]] - issued_at[available]
        actual_station[rows[available]] = visits[next_visit[available], 2].astype(int)
        previous = np.searchsorted(times, issued_at, side="left")
        earlier_swaps[rows] = previous
        has_history = previous > 0
        past_hours[rows[has_history]] = issued_at[has_history] - times[previous[has_history] - 1]
        # Reuse station rankings for every check that sees the same prior visit history.
        station_counts: Counter[int] = Counter()
        consumed = 0
        for n in np.unique(previous):
            station_counts.update(visits[consumed:n, 2].astype(int))
            consumed = n
            choices = [s for s, _ in station_counts.most_common(3)]
            registered = int(home[driver])
            if len(choices) < 3 and registered >= 0 and registered not in choices:
                choices.append(registered)
            top[rows[previous == n], : len(choices)] = choices

    labels = _window(actual_eta, hours_left)
    return ArrivalRows(
        arrival_features(checks[:, 2], checks[:, 3], hour, earlier_swaps, past_hours),
        issue,
        drivers,
        np.floor((first_local_hour + issue) / 24.0).astype(int),
        label_end,
        labels,
        actual_eta <= 4.0,
        _window(checks[:, 3], hours_left),
        np.where(labels != NOT_TODAY, actual_station, -1),
        top,
    )


def _reliability(target: np.ndarray, probability: np.ndarray) -> list[dict]:
    bins = np.minimum((probability * 10).astype(int), 9)
    curve = []
    for i in np.unique(bins):
        keep = bins == i
        curve.append(
            {
                "bin": int(i),
                "count": int(keep.sum()),
                "mean_probability": float(probability[keep].mean()),
                "observed_fraction": float(target[keep].mean()),
            }
        )
    return curve


def _score(labels: np.ndarray, within_four: np.ndarray, probability: np.ndarray) -> dict:
    imminent_p = probability[:, :2].sum(axis=1)
    no_today_p = probability[:, NOT_TODAY]
    imminent = imminent_p >= 0.5
    no_today = labels == NOT_TODAY
    predicted_no_today = no_today_p >= 0.5
    # The long grace period for false calls does not make a late swap imminent.
    same_day_hour = labels < 2
    false_imminent = imminent & ~within_four
    return {
        "checks": int(labels.size),
        "imminent_calls": int(imminent.sum()),
        "same_day_under_1h": int(same_day_hour.sum()),
        "missed_same_day_under_1h": int((same_day_hour & ~imminent).sum()),
        "same_day_under_1h_recall": (
            float(imminent[same_day_hour].mean()) if same_day_hour.any() else None
        ),
        "false_imminent_calls": int(false_imminent.sum()),
        "false_imminent_per_call": float(false_imminent[imminent].mean())
        if imminent.any()
        else None,
        "false_imminent_per_check": float(false_imminent.mean()),
        "no_today_calls": int(predicted_no_today.sum()),
        "correct_no_today_per_call": (
            float(no_today[predicted_no_today].mean()) if predicted_no_today.any() else None
        ),
        "correct_no_today": int((no_today & predicted_no_today).sum()),
        "imminent_calibration": _reliability(same_day_hour, imminent_p),
        "no_today_calibration": _reliability(no_today, no_today_p),
        "window_brier": float(
            np.mean(np.square(probability - np.eye(len(WINDOWS))[labels]).sum(axis=1))
        ),
        "log_loss": float(
            -np.log(np.maximum(probability[np.arange(labels.size), labels], 1e-9)).mean()
        ),
    }


class ArrivalTimingModel:
    """Six probabilities in WINDOWS order, including windows absent in the fit."""

    def __init__(self, features: np.ndarray, labels: np.ndarray) -> None:
        if np.unique(labels).size < 2:
            raise ValueError("need at least two observed timing windows in training")
        self._model = lgb.LGBMClassifier(
            n_jobs=1, random_state=0, deterministic=True, force_col_wise=True, **LGB
        ).fit(features, labels)

    def predict(self, features: np.ndarray) -> np.ndarray:
        probability = np.zeros((len(features), len(WINDOWS)))
        if len(features):
            probability[:, self._model.classes_] = self._model.predict_proba(features)
        return probability


def evaluate_arrivals(
    rows: ArrivalRows, *, held_out_from_h: float, busy_days: Collection[int] = ()
) -> dict:
    """Fit six-window timing probabilities and compare with live-drain on later checks."""
    train = rows.observed_through_h <= held_out_from_h
    test = rows.issue_h >= held_out_from_h
    if not test.any():
        raise ValueError("need fully observed held-out checks")
    model = ArrivalTimingModel(rows.features[train], rows.labels[train])
    probability = model.predict(rows.features[test])
    baseline = np.eye(len(WINDOWS))[rows.live_classes[test]]
    labels, within_four = rows.labels[test], rows.within_four_hours[test]
    actual, top = rows.actual_stations[test], rows.top_stations[test]
    visited = actual >= 0
    report = {
        "windows": WINDOWS,
        "train_checks": int(train.sum()),
        "test_checks": int(test.sum()),
        "dropped_across_split": int((~train & ~test).sum()),
        "model": _score(labels, within_four, probability),
        "live_drain": _score(labels, within_four, baseline),
        "station_history_top3_hits": int((top[visited] == actual[visited, None]).any(axis=1).sum()),
        "station_history_top3_count": int(visited.sum()),
    }
    if busy_days:
        busy = np.isin(rows.local_day[test], list(busy_days))
        report["busy_days"] = {
            "local_days": sorted(set(busy_days)),
            "checks": int(busy.sum()),
            **{
                name: _score(labels[busy], within_four[busy], predictions[busy])
                if busy.any()
                else None
                for name, predictions in (("model", probability), ("live_drain", baseline))
            },
        }
    return report
