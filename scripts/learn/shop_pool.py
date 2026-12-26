"""Part 14. Estimate the shop income pool over one paired simulation period.

Run with two meta.json files from the same station ordering. As in scripts/frontier.py
and scripts/s10_report.py, each completed shop visit earns the operator's share.
Settle once per shop over the run. Net savings supplied by the caller should already
include terminal correction, driver time and incentives, before shop compensation.
"""

from __future__ import annotations

import argparse
import json
from math import isfinite
from pathlib import Path

import numpy as np
import yaml

from bg.common.config import project_root


def shop_pool(baseline: dict, challenger: dict, share: float, savings: dict[str, float]) -> dict:
    """Keep shop losses separate so a gain at a neighbour cannot erase a payment."""
    for key in (
        "world_version",
        "city",
        "seed",
        "start",
        "days",
        "drivers",
        "stations",
        "batteries",
    ):
        if baseline[key] != challenger[key]:
            raise ValueError(f"paired exports differ on {key}")
    if baseline["station_nearest_km"] != challenger["station_nearest_km"]:
        raise ValueError("station layout or ordering differs between paired exports")
    if not baseline["crn"] or not challenger["crn"]:
        raise ValueError("use paired runs with common random numbers")
    if baseline["policy"] != "baseline" or challenger["policy"] == "baseline":
        raise ValueError("supply baseline first and a challenger second")
    if not isfinite(share) or share <= 0 or not all(isfinite(x) for x in savings.values()):
        raise ValueError("need a positive operator share and finite savings")

    def totals(run: dict) -> np.ndarray:
        counts = np.asarray(run["shop_visits_daily"])
        if (
            counts.ndim != 2
            or not counts.shape[0]
            or counts.shape[1] != run["stations"]
            or not np.issubdtype(counts.dtype, np.integer)
            or (counts < 0).any()
        ):
            raise ValueError("need daily nonnegative integer visits for every shop")
        if counts.sum() != run["v2"]["visits"]:
            raise ValueError("shop totals disagree with the completed visit count")
        return counts.sum(axis=0)

    before, after = totals(baseline), totals(challenger)
    delta = (after - before) * share
    payout = np.maximum(-delta, 0)
    pool = float(payout.sum())
    active = before > 0
    changes = delta[active] / (before[active] * share) * 100
    return {
        "seed": baseline["seed"],
        "days": baseline["days"],
        "rupees_per_visit_assumption": share,
        "shops_without_baseline_visits": int((~active).sum()),
        "income_change_pct_active_shops": (
            dict(
                zip(
                    ("worst", "p10", "median"),
                    np.percentile(changes, [0, 10, 50]).tolist(),
                    strict=True,
                )
            )
            if changes.size
            else None
        ),
        "pool_rupees": pool,
        "payment_by_shop_index_rupees": {int(i): float(payout[i]) for i in np.flatnonzero(payout)},
        "budget": {
            name: {
                "net_before_pool_rupees": amount,
                "net_after_pool_rupees": amount - pool,
                "unfunded_rupees": max(0.0, pool - max(0.0, amount)),
            }
            for name, amount in savings.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("challenger", type=Path)
    parser.add_argument(
        "--net-rupees", nargs=3, type=float, required=True, metavar=("LOW", "MID", "HIGH")
    )
    args = parser.parse_args()
    try:
        sources = yaml.safe_load(
            (project_root() / "config/sources.yaml").read_text(encoding="utf-8")
        )
        share = float(sources["economics"]["operator_share_rupees"]["value"])
        result = shop_pool(
            json.loads(args.baseline.read_text(encoding="utf-8")),
            json.loads(args.challenger.read_text(encoding="utf-8")),
            share,
            dict(zip(("low", "mid", "high"), args.net_rupees, strict=True)),
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
