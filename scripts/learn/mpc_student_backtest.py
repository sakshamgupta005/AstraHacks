"""Train and check the fast charging student on recorded observable MPC snapshots."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from bg.brain.mpc.model import Knobs, StationState
from bg.brain.mpc.planner import default_knobs
from bg.learn.mpc_student import MPCSnapshot, MPCStudent


def read_snapshots(paths: Sequence[Path]) -> tuple[set[str], list[MPCSnapshot]]:
    """Read JSON lines with run_id, stock, forecast demand, rush and holding cost."""
    runs = set()
    snapshots = []
    for path in dict.fromkeys(p.resolve() for p in paths):
        with path.open(encoding="utf-8") as file:
            for line_number, line in enumerate(file, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if not isinstance(row["run_id"], str) or not row["run_id"]:
                        raise ValueError("run_id must identify the recorded run")
                    fallback = row.get("fallback", False)
                    if type(fallback) is not bool:
                        raise ValueError("fallback must be boolean")
                    if "start" in row and not fallback and not isinstance(row["start"], list):
                        raise ValueError(
                            "start must be a list of pack IDs for successful decisions"
                        )
                    snapshot = MPCSnapshot(
                        StationState(**row["stock"]),
                        np.asarray(row["demand"], dtype=float),
                        np.asarray(row["rush"], dtype=bool),
                        float(row["hold_rupees_per_pack_slot"]),
                        start=tuple(row["start"]) if not fallback and "start" in row else None,
                        fallback=fallback,
                        solve_s=row.get("solve_s"),
                    )
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError(f"{path} line {line_number}: {error}") from error
                runs.add(row["run_id"])
                snapshots.append(snapshot)
    return runs, snapshots


def matching_knobs(paths: Sequence[Path], explicit: Path | None = None) -> Knobs:
    """Check recorded teacher settings across both cohorts before fitting."""
    files = {path.resolve().with_name("knobs.json") for path in paths}
    settings = [path for path in files if path.is_file()]
    if explicit is not None:
        settings.append(explicit)
    elif settings and len(settings) != len(files):
        raise ValueError("missing knobs.json for part of the export; supply --knobs")
    if not settings:
        return default_knobs()
    reference = Knobs(**json.loads(settings[0].read_text(encoding="utf-8")))
    for path in settings[1:]:
        if Knobs(**json.loads(path.read_text(encoding="utf-8"))) != reference:
            raise ValueError(f"MPC settings differ between {settings[0]} and {path}")
    return reference


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--train", type=Path, nargs="+", required=True, help="training snapshot JSONL files"
    )
    parser.add_argument(
        "--test", type=Path, nargs="+", required=True, help="held-out snapshot JSONL files"
    )
    parser.add_argument(
        "--knobs", type=Path, help="JSON configuration for matching teacher settings"
    )
    args = parser.parse_args()
    try:
        train_runs, train = read_snapshots(args.train)
        test_runs, test = read_snapshots(args.test)
        if overlap := train_runs & test_runs:
            raise ValueError(f"training and held-out runs overlap: {', '.join(sorted(overlap))}")
        knobs = matching_knobs([*args.train, *args.test], args.knobs)
        student = MPCStudent(train, knobs)
        result = student.evaluate(test)
    except (OSError, TypeError, ValueError) as error:
        parser.error(str(error))

    print(
        json.dumps(
            {
                "train_runs": sorted(train_runs),
                "held_out_runs": sorted(test_runs),
                "training_charge_classes": student.training_rows,
                "training_teacher_failures": student.teacher_failures,
                **result,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
