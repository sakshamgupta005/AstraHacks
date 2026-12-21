"""Compare next-swap predictions using a recorded scheduler run."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from bg.learn.arrival_backtest import ArrivalRows, evaluate_arrivals, prepare_arrivals


def load_arrivals(run_dir: Path) -> ArrivalRows:
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    with np.load(run_dir / "bots.npz") as run, np.load(run_dir / "arrivals.npz") as arrivals:
        checks = np.column_stack(
            (arrivals["t"] / 3600.0, arrivals["drv"], arrivals["habit_h"], arrivals["live_h"])
        )
        swaps = run["visits"][:, [0, 1, 2]].astype(float)
        swaps[:, 0] /= 3600.0
        return prepare_arrivals(
            checks,
            swaps,
            run["home"],
            first_local_hour=((float(run["start"]) + float(run["tz_s"])) / 3600.0) % 24.0,
            observed_until_h=float(meta["days"]) * 24.0,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "run", type=Path, help="existing run directory with bots.npz and arrivals.npz"
    )
    parser.add_argument("--held-out-from-hour", type=float, required=True)
    parser.add_argument(
        "--busy-days",
        type=int,
        nargs="+",
        default=(),
        help="preselected local day indices from run start",
    )
    args = parser.parse_args()
    try:
        rows = load_arrivals(args.run)
        result = evaluate_arrivals(
            rows, held_out_from_h=args.held_out_from_hour, busy_days=args.busy_days
        )
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))

    print(
        json.dumps(
            {"cohort": "logged checks with completed observation windows", **result}, indent=2
        )
    )


if __name__ == "__main__":
    main()
