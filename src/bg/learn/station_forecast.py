"""Offline one-hour-ahead comparison on observed station pack demand."""

from __future__ import annotations

from collections.abc import Collection
from numbers import Integral

import lightgbm as lgb
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import ArrayLike

from bg.learn.forecasts import LGB

HOURS_PER_DAY = 24
HOURS_PER_WEEK = 7 * HOURS_PER_DAY


def _features(counts: np.ndarray, first_weekday: int, first_hour: int) -> tuple[np.ndarray, ...]:
    stations, hours = counts.shape
    target_hours = np.arange(HOURS_PER_WEEK, hours)
    shape = (stations, len(target_hours))
    local_time = first_hour + target_hours
    same_hour = np.stack([counts[:, target_hours - days * HOURS_PER_DAY] for days in range(1, 8)])
    last_week = same_hour[-1]
    # StationForecaster.point averages this hour across the seven finished local days.
    seasonal = same_hour.mean(axis=0)
    features = np.stack(
        (
            np.broadcast_to(np.arange(stations)[:, None], shape),
            np.broadcast_to(local_time % HOURS_PER_DAY, shape),
            np.broadcast_to((first_weekday + local_time // HOURS_PER_DAY) % 7, shape),
            counts[:, target_hours - 1],
            same_hour[0],
            last_week,
            seasonal,
            sliding_window_view(counts, 3, axis=1)[:, target_hours - 3].mean(axis=-1),
            sliding_window_view(counts, HOURS_PER_DAY, axis=1)[
                :, target_hours - HOURS_PER_DAY
            ].mean(axis=-1),
        ),
        axis=-1,
    )
    return features, last_week, seasonal


def _station_rush(counts: np.ndarray, first_hour: int, start: int, ratio: float) -> np.ndarray:
    # Scheduler active-hour rule, frozen at each local midnight.
    hours = first_hour + np.arange(start, counts.shape[1])
    days, local = divmod(hours, HOURS_PER_DAY)
    midnight = np.unique(days) * HOURS_PER_DAY - first_hour
    if midnight[0] < HOURS_PER_WEEK:
        raise ValueError("station rush requires seven complete local days before scoring")
    history = sliding_window_view(counts, HOURS_PER_WEEK, axis=1)[:, midnight - HOURS_PER_WEEK]
    profile = history.reshape(len(counts), len(midnight), 7, 24).mean(axis=2)
    active = profile > 0
    base = profile.sum(axis=2) / np.maximum(active.sum(axis=2), 1)
    rush = active & (profile >= ratio * base[:, :, None])
    return rush[:, days - days[0], local]


def _score(
    actual: np.ndarray,
    point: np.ndarray,
    calibration_errors: np.ndarray,
    rush: np.ndarray,
) -> dict[str, float | None]:
    # One-sided finite-sample ranks for the two 10% tails of the signed residuals.
    errors = np.sort(calibration_errors, axis=None)
    rank = (errors.size + 1) // 10
    p10 = np.maximum(point + errors[rank - 1], 0.0)
    p90 = np.maximum(point + errors[-rank], 0.0)
    abs_error = np.abs(actual - point)
    return {
        "mae": float(abs_error.mean()),
        "rush_mae": float(abs_error.mean(where=rush)) if rush.any() else None,
        "coverage_p10_p90": float(((actual >= p10) & (actual <= p90)).mean()),
        "mean_interval_width": float((p90 - p10).mean()),
    }


def evaluate_station_forecast(
    pack_counts: ArrayLike,
    *,
    train_until: int,
    calibration_until: int,
    first_weekday: int,
    rush_hours: Collection[int] = (),
    rush_ratio: float | None = None,
    first_hour: int = 0,
) -> dict:
    """Compare one global Tweedie LightGBM to two seasonal baselines.

    Supply non-negative observed pack counts as ``(stations, consecutive local hours)``
    including zero-count hours. Station row order stays fixed. ``first_weekday`` is
    Monday=0 through Sunday=6 and ``first_hour`` is the first column's local hour.

    The first 168 hours provide history. The model fits targets before ``train_until``.
    Signed-residual calibration covers ``[train_until, calibration_until)`` and
    scoring covers ``[calibration_until, end)``. Each prediction uses only completed
    prior hours, including during rolling evaluation. The model and interval offsets
    stay fixed throughout scoring. The nominal interval targets 80% coverage. Measured
    coverage comes from the test block because station-hour residuals can be dependent.

    Use rush_ratio for station-specific peaks from seven finished days, or specify
    fixed hours. ``rush_hours`` contains local hours selected before scoring. Every strategy uses
    the same chronological split and rush definition. ``rush_mae`` is None when there
    are no rush hours in the test block. Errors and interval widths are in packs/hour.
    """
    counts = np.asarray(pack_counts, dtype=float)
    if counts.ndim != 2 or not counts.shape[0]:
        raise ValueError("pack_counts must have shape (stations, hours) with at least one station")
    if not np.isfinite(counts).all() or (counts < 0).any():
        raise ValueError("pack_counts must contain finite, non-negative observations")
    if not (
        isinstance(train_until, Integral)
        and isinstance(calibration_until, Integral)
        and HOURS_PER_WEEK < train_until < calibration_until < counts.shape[1]
    ):
        raise ValueError("require 168 < train_until < calibration_until < number of hours")
    if not (
        isinstance(first_weekday, Integral)
        and 0 <= first_weekday < 7
        and isinstance(first_hour, Integral)
        and 0 <= first_hour < HOURS_PER_DAY
    ):
        raise ValueError("first_weekday must be in 0..6 and first_hour in 0..23")
    if any(not isinstance(h, Integral) or not 0 <= h < HOURS_PER_DAY for h in rush_hours):
        raise ValueError("rush_hours must contain local hours in 0..23")
    n_calibration = (calibration_until - train_until) * counts.shape[0]
    if n_calibration < 9:
        raise ValueError("at least nine calibration station-hours are needed for finite P10/P90")

    targets = counts[:, HOURS_PER_WEEK:]
    fit_end = train_until - HOURS_PER_WEEK
    cal_end = calibration_until - HOURS_PER_WEEK
    fit_targets = targets[:, :fit_end].ravel()
    if fit_targets.size < 2:
        raise ValueError("at least two training station-hours are needed for the Tweedie fit")
    if not fit_targets.any():
        raise ValueError(
            "Tweedie fit needs at least one positive pack count in its training targets"
        )
    features, last_week, seasonal = _features(counts, first_weekday, first_hour)
    fit_features = features[:, :fit_end].reshape(-1, features.shape[-1])
    held_out = features[:, fit_end:]
    model = lgb.LGBMRegressor(
        objective="tweedie",
        n_jobs=1,
        random_state=0,
        deterministic=True,
        force_col_wise=True,
        **LGB,
    ).fit(fit_features, fit_targets, categorical_feature=[0, 1, 2])
    tweedie = model.booster_.predict(
        held_out.reshape(-1, held_out.shape[-1]), num_threads=1
    ).reshape(held_out.shape[:2])
    actual = targets[:, cal_end:]
    calibration = targets[:, fit_end:cal_end]
    cut = cal_end - fit_end
    local_hours = (first_hour + np.arange(calibration_until, counts.shape[1])) % HOURS_PER_DAY
    if rush_ratio is not None:
        if len(rush_hours) or not np.isfinite(rush_ratio) or rush_ratio <= 0:
            raise ValueError("use a positive finite rush_ratio alone")
        rush = _station_rush(counts, first_hour, calibration_until, rush_ratio)
    else:
        rush = np.broadcast_to(np.isin(local_hours, list(rush_hours)), actual.shape)
    predictions = {
        "tweedie": tweedie,
        "last_week": last_week[:, fit_end:],
        "seasonal_naive": seasonal[:, fit_end:],
    }
    return {
        "fit_station_hours": fit_targets.size,
        "calibration_station_hours": n_calibration,
        "test_station_hours": actual.size,
        "test_rush_station_hours": int(rush.sum()),
        "models": {
            name: _score(actual, point[:, cut:], calibration - point[:, :cut], rush)
            for name, point in predictions.items()
        },
    }
