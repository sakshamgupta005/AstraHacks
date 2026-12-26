"""Backtest hourly pack forecasts using an existing run's observed swaps."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from math import ceil, floor
from pathlib import Path

import numpy as np

from bg.learn.station_forecast import evaluate_station_forecast

SECONDS_PER_HOUR = 3600


def load_pack_counts(run_dir: Path) -> tuple[np.ndarray, datetime]:
    """Count handed-out packs by station and complete local clock hour."""
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    with np.load(run_dir / "bots.npz") as run:
        visits = run["visits"]  # elapsed seconds, driver, station, charge in, packs, partial
        local_start = float(run["start"]) + float(run["tz_s"])
    local_end = local_start + float(meta["days"]) * 24 * SECONDS_PER_HOUR
    first_hour = ceil(local_start / SECONDS_PER_HOUR)
    end_hour = floor(local_end / SECONDS_PER_HOUR)
    if end_hour <= first_hour:
        raise ValueError("the run has no complete local clock hours")

    counts = np.zeros((int(meta["stations"]), end_hour - first_hour))
    hours = np.floor((local_start + visits[:, 0]) / SECONDS_PER_HOUR).astype(int) - first_hour
    observed = (hours >= 0) & (hours < counts.shape[1])
    stations = visits[observed, 2].astype(int)
    if ((stations < 0) | (stations >= counts.shape[0])).any():
        raise ValueError("visit station index is outside the run's registered stations")
    np.add.at(counts, (stations, hours[observed]), visits[observed, 4])
    first_local = datetime.fromtimestamp(first_hour * SECONDS_PER_HOUR, UTC).replace(tzinfo=None)
    return counts, first_local


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="existing run directory with meta.json and bots.npz")
    parser.add_argument(
        "--train-until", type=int, required=True, help="first calibration hour index"
    )
    parser.add_argument(
        "--calibration-until", type=int, required=True, help="first test hour index"
    )
    rush = parser.add_mutually_exclusive_group(required=True)
    rush.add_argument("--rush-hours", type=int, nargs="+", help="local hours 0 to 23")
    rush.add_argument("--rush-ratio", type=float, help="station peak relative to active-hour mean")
    args = parser.parse_args()

    try:
        counts, first_local = load_pack_counts(args.run)
        result = evaluate_station_forecast(
            counts,
            train_until=args.train_until,
            calibration_until=args.calibration_until,
            first_weekday=first_local.weekday(),
            first_hour=first_local.hour,
            rush_hours=args.rush_hours or (),
            rush_ratio=args.rush_ratio,
        )
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))

    print(
        json.dumps(
            {
                "observations": "completed pack handouts",
                "first_local_hour": first_local.isoformat(),
                "train_until": args.train_until,
                "calibration_until": args.calibration_until,
                "rush_hours": sorted(set(args.rush_hours or ())),
                "rush_ratio": args.rush_ratio,
                **result,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
