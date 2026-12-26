"""Replay an observable cluster snapshot with optional learned follow-through probabilities."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from scripts.learn.follow_through_backtest import read_offer_exports

from bg.brain.mpc.model import StationState
from bg.learn.cluster_plan import ClusterStation, RedirectCandidate, plan_cluster
from bg.learn.follow_through import FollowThroughModel, OfferFeatures


def replay(snapshot: dict[str, Any], training_logs: Sequence[Path] = ()) -> dict[str, Any]:
    stations = []
    for row in snapshot["stations"]:
        values = dict(row)
        values["stock"] = StationState(**values["stock"])
        stations.append(ClusterStation(**values))

    candidates = [dict(row) for row in snapshot["redirects"]]
    model_info: dict[str, Any] = {"source": "supplied"}
    if training_logs and candidates:
        if any("follow_through" in row for row in candidates):
            raise ValueError(
                "choose supplied probabilities or offer calibration logs for the replay"
            )
        examples, _ = read_offer_exports(training_logs)
        model = FollowThroughModel(examples)
        features = [OfferFeatures(**row.pop("features")) for row in candidates]
        for row, probability in zip(candidates, model.predict(features), strict=True):
            row["follow_through"] = float(probability)
        model_info = {
            "source": "trained_on_offers",
            "method": model.calibration,
            "offers": len(examples),
        }
    offers = [RedirectCandidate(**row) for row in candidates]
    settings = {"stockout_rupees": float(snapshot["stockout_rupees"])}
    if "time_limit_s" in snapshot:
        settings["time_limit_s"] = float(snapshot["time_limit_s"])

    baseline = plan_cluster(stations, [], **settings)
    joint = plan_cluster(stations, offers, **settings)
    return {
        "probabilities": model_info,
        "candidate_probabilities": [asdict(offer) for offer in offers],
        "charge_only": asdict(baseline) if baseline is not None else None,
        "joint": asdict(joint) if joint is not None else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "snapshot", type=Path, help="JSON with station state, eligible redirects and stockout cost"
    )
    parser.add_argument(
        "--train-offers", nargs="+", type=Path, default=(), help="run directories with offers.jsonl"
    )
    args = parser.parse_args()
    try:
        inputs = json.loads(args.snapshot.read_text(encoding="utf-8"))
        result = replay(inputs, args.train_offers)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
