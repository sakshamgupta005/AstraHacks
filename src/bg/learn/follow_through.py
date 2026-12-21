"""Estimate the chance a look-ahead offer leads to a completed swap at its target."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from math import cos, log1p, sin, tau
from typing import Any

import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss
from sklearn.model_selection import GroupShuffleSplit, StratifiedGroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


@dataclass(frozen=True, slots=True)
class OfferFeatures:
    distance_km: float
    coins: int
    hour: float
    eta_h: float
    segment: int
    previous_offers: int
    previous_accepts: int

    def values(self) -> tuple[float, ...]:
        angle = self.hour * tau / 24.0
        return (
            self.distance_km,
            log1p(self.coins),
            sin(angle),
            cos(angle),
            self.eta_h,
            float(self.segment),
            log1p(self.previous_offers),
            (self.previous_accepts + 1) / (self.previous_offers + 2),
        )


@dataclass(frozen=True, slots=True)
class Example:
    driver: tuple[str, int]
    features: OfferFeatures
    target_swap: bool


# A window fully observed without a completed swap is a negative for this target.
# It does not reveal whether the driver visited without completing a swap.
LABELS = {
    "declined": False,
    "swap_elsewhere": False,
    "no_swap_observed": False,
    "swap_at_target": True,
}


def examples_from_log(run_id: str, rows: Iterable[dict[str, Any]]) -> tuple[list[Example], dict]:
    """Use replies before each offer as features and completed observation windows as labels.

    Driver IDs are scoped to their simulated run. Supply the complete offer log. Rows
    with the same timestamp retain their recorded order. Older logs still contribute
    replies to history when available, even when they lack the follow-through fields.
    """
    history: dict[int, tuple[int, int]] = defaultdict(lambda: (0, 0))
    examples = []
    counts: Counter[str] = Counter()
    for row in sorted((r for r in rows if r["kind"] == "lookahead"), key=lambda r: r["t"]):
        driver = int(row["driver"])
        seen, yes = history[driver]
        outcome = row.get("follow_through", {}).get("status", "legacy")
        counts[outcome] += 1
        if outcome in LABELS and row.get("distance_km") is not None:
            features = OfferFeatures(
                distance_km=float(row["distance_km"]),
                coins=int(row["coins"]),
                hour=float(row["hour"]),
                eta_h=float(row["eta_h"]),
                segment=int(row["segment"]),
                previous_offers=seen,
                previous_accepts=yes,
            )
            examples.append(Example((run_id, driver), features, LABELS[outcome]))
        elif outcome in LABELS:
            counts["missing_distance"] += 1
        history[driver] = (seen + 1, yes + int(row["accepted"]))
    return examples, dict(counts)


class FollowThroughModel:
    """Regularized logistic model with optional grouped sigmoid calibration."""

    def __init__(self, training: Sequence[Example]) -> None:
        target = np.array([sample.target_swap for sample in training], dtype=bool)
        if np.unique(target).size != 2:
            raise ValueError("training needs examples both with and without a target swap")
        features = [sample.features.values() for sample in training]
        pipeline = make_pipeline(StandardScaler(), LogisticRegression(max_iter=500))
        self._model = pipeline
        self.calibration = "none"
        groups = _driver_groups(training)
        n_splits = min(3, np.unique(groups).size, int(np.bincount(target).min()))
        if n_splits >= 2:
            grouped = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=0)
            folds = list(grouped.split(features, target, groups))
            if all(held_out.size and np.unique(target[fit]).size == 2 for fit, held_out in folds):
                self._model = CalibratedClassifierCV(
                    pipeline, method="sigmoid", cv=folds, ensemble=False, n_jobs=1
                )
                self.calibration = "grouped_sigmoid"
        self._model.fit(features, target)

    def predict(self, features: Sequence[OfferFeatures]) -> np.ndarray:
        if not features:
            return np.empty(0, dtype=float)
        return self._model.predict_proba([candidate.values() for candidate in features])[:, 1]


def _score(actual: np.ndarray, probability: np.ndarray) -> dict[str, Any]:
    # Fixed-width bins keep the two reliability curves directly comparable.
    bins = np.minimum((probability * 10).astype(int), 9)
    reliability = []
    for i in np.unique(bins):
        rows = bins == i
        reliability.append(
            {
                "bin": int(i),
                "count": int(rows.sum()),
                "mean_probability": float(probability[rows].mean()),
                "observed_fraction": float(actual[rows].mean()),
            }
        )
    return {
        "brier": float(brier_score_loss(actual, probability)),
        "log_loss": float(log_loss(actual, probability, labels=[False, True])),
        "reliability": reliability,
    }


def _driver_groups(examples: Sequence[Example]) -> np.ndarray:
    driver_ids = {driver: i for i, driver in enumerate(sorted({row.driver for row in examples}))}
    return np.array([driver_ids[row.driver] for row in examples], dtype=int)


def evaluate_follow_through(
    examples: Sequence[Example], *, holdout_fraction: float = 0.25
) -> dict[str, Any]:
    """Evaluate without allowing a driver's offers in both the train and holdout sets."""
    groups = _driver_groups(examples)
    if np.unique(groups).size < 2:
        raise ValueError("need usable outcomes from at least two drivers for a grouped holdout")
    split = GroupShuffleSplit(n_splits=1, test_size=holdout_fraction, random_state=0)
    train_idx, test_idx = next(split.split(groups, groups=groups))
    train = [examples[i] for i in train_idx]
    held_out = [examples[i] for i in test_idx]
    model = FollowThroughModel(train)
    actual = np.array([row.target_swap for row in held_out], dtype=bool)
    probability = model.predict([row.features for row in held_out])
    rate = (sum(row.target_swap for row in train) + 1) / (len(train) + 2)
    return {
        "train_drivers": int(np.unique(groups[train_idx]).size),
        "held_out_drivers": int(np.unique(groups[test_idx]).size),
        "train_offers": len(train),
        "held_out_offers": len(held_out),
        "held_out_target_swaps": int(actual.sum()),
        "calibration": model.calibration,
        "model": _score(actual, probability),
        "training_rate_baseline": _score(actual, np.full(actual.size, rate)),
    }
