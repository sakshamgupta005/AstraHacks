"""Reconcile all measured worlds and summarize label conflicts without mixing splits."""

import json
import sys
from pathlib import Path

import pandas as pd

from bg.learn.dataset import conflicts
from bg.learn.validation import admissible
from bg.learn.worlds import Settings


def summarize(root):
    validation = json.loads((root / "validation.json").read_text())
    candidates = {row["world"]: row for row in validation["results"]}
    rows = []
    for path in sorted(root.glob("*/*/dataset.json")):
        folder = path.parent
        meta = json.loads(path.read_text())
        cfg = Settings(**meta["settings"])
        measures = json.loads((folder / "teacher.json").read_text())
        base = measures["baseline"]
        if not admissible(base, measures["teacher"]):
            raise ValueError(f"Teacher service failure in {cfg.key}")
        row = dict(
            split=cfg.split,
            status="Implemented and measured",
            world=cfg.key,
            seed=cfg.seed,
            packs=cfg.packs,
            stations=cfg.size,
            hours=cfg.hours,
            rows=meta["rows"],
            solve_seconds=measures["solve_s"],
            dataset_seconds=meta["seconds"],
            collect_seconds=json.loads((folder / "trace.json").read_text())["seconds"],
            **{f"baseline_{k}": v for k, v in base.items()},
        )
        for key in ("inventory_gap", "handout_gap"):
            row[key + "_pp"] = 100 * measures[key] / base["wear"]
        row["oracle_cut_pct"] = 100 * (1 - measures["projected_oracle_wear"] / base["wear"])
        scores = {"teacher": measures["teacher"]}
        if cfg.split == "validation":
            result = candidates.pop(cfg.key)
            if result["baseline"] != base:
                raise ValueError(f"Baseline mismatch in {cfg.key}")
            scores.update({name: result[name] for name in ("gbt", "gnn")})
        for name, score in scores.items():
            row[name + "_cut_pct"] = 100 * (1 - score["wear"] / base["wear"])
            row.update({f"{name}_{k}": v for k, v in score.items()})
        rows.append(row)
    if candidates:
        raise ValueError("Validation refers to missing datasets")
    table = pd.DataFrame(rows).sort_values(["seed", "packs"])
    table.to_csv(root / "measurements.csv", index=False)
    columns = [
        "soc",
        "temp",
        "ready",
        "free",
        "p50",
        "hour",
        "recent",
        "choice",
        "expert",
        "complete",
        "hold_out",
        "start_charge_out",
        "continue_out",
    ]
    summary = []
    for (split, packs), group in table.groupby(["split", "packs"]):
        frame = pd.concat(
            [
                pd.read_parquet(root / key / "decisions.parquet", columns=columns)
                for key in group.world
            ],
            ignore_index=True,
        )
        outcomes = frame.loc[frame.complete, ["hold_out", "start_charge_out", "continue_out"]]
        stats = conflicts(frame)
        summary.append(
            dict(
                split=split,
                packs=packs,
                status="Implemented and measured",
                **stats,
                majority_accuracy=1 - stats["minority"] / stats["rows"],
                hold_accuracy=1 - frame.loc[frame.choice, "expert"].mean(),
                always_zero_brier=outcomes.sum().sum() / outcomes.count().sum(),
            )
        )
    pd.DataFrame(summary).to_csv(root / "conflicts.csv", index=False)


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
