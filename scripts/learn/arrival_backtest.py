"""Compare next-swap predictions using a recorded scheduler run."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from bg.learn.arrival_backtest import ArrivalRows, evaluate_arrivals, prepare_arrivals


def load_arrivals(run_dir: Path, *, after_swap: bool = False) -> ArrivalRows:
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    with np.load(run_dir / "bots.npz") as run:
        swaps = run["visits"][:, [0, 1, 2]].astype(float)
        swaps[:, 0] /= 3600.0
        if after_swap:
            # One check per driver and timestamp, immediately after all concurrent swaps.
            events = np.unique(swaps[:, :2], axis=0)
            checks = np.full((len(events), 4), np.inf)
            checks[:, 0] = np.nextafter(events[:, 0], np.inf)
            checks[:, 1] = events[:, 1]
        else:
            with np.load(run_dir / "arrivals.npz") as arrivals:
                checks = np.column_stack(
                    (
                        arrivals["t"] / 3600.0,
                        arrivals["drv"],
                        arrivals["habit_h"],
                        arrivals["live_h"],
                    )
                )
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
        "run", type=Path, help="run directory with bots.npz and, for timing, arrivals.npz"
    )
    parser.add_argument("--held-out-from-hour", type=float, required=True)
    parser.add_argument(
        "--busy-days",
        type=int,
        nargs="+",
        default=(),
        help="preselected local day indices from run start",
    )
    parser.add_argument(
        "--station-only",
        action="store_true",
        help="score next stations after swaps using bots.npz alone",
    )
    args = parser.parse_args()
    try:
        if args.station_only and args.busy_days:
            raise ValueError("busy-day timing requires logged arrival checks")
        rows = load_arrivals(args.run, after_swap=args.station_only)
        if args.station_only:
            visited = (rows.issue_h >= args.held_out_from_hour) & (rows.actual_stations >= 0)
            if not visited.any():
                raise ValueError("no fully observed same-day next swaps after the cutoff")
            actual = rows.actual_stations[visited]
            hits = rows.top_stations[visited] == actual[:, None]
            with np.load(args.run / "bots.npz") as run:
                homes = run["home"][rows.driver_ids[visited]]
            print(
                json.dumps(
                    {
                        "cohort": "post-swap checks with another completed swap that local day",
                        "held_out_from_hour": args.held_out_from_hour,
                        "same_day_next_swaps": len(actual),
                        "home_hits": int((homes == actual).sum()),
                        "top1_hits": int(hits[:, 0].sum()),
                        "top3_hits": int(hits.any(axis=1).sum()),
                    },
                    indent=2,
                )
            )
            return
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
