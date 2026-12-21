"""Compare explicit start slots with the reproduced Stage 3 five-minute controller."""

import argparse
import json
from pathlib import Path

import numpy as np

from bg.learn.expert import Replay
from bg.learn.start_slots import Requests, SlotGraph, SlotTrees, evaluate_slots, teacher_requests
from bg.learn.validation import admissible, select
from bg.learn.worlds import Settings


def cohorts():
    development = [Settings(seed) for seed in (100, 101, 102, 103)] + [
        Settings(104, size=5, hours=48),
        Settings(105, size=4),
        Settings(106, hours=48),
    ]
    validation = [
        Settings(seed, packs=packs) for packs in (8000, 10000) for seed in (50000, 50001, 50002)
    ]
    return development, validation


def load(root, cfg):
    folder = root / cfg.key
    trace = json.loads((folder / "trace.json").read_text())
    if Settings(**trace["settings"]) != cfg:
        raise ValueError(f"mismatched trace for {cfg.key}")
    return Replay(trace), np.load(folder / "teacher.npy")


def run(root, output):
    development, validation = cohorts()
    batches = [teacher_requests(*load(root, cfg)) for cfg in development]
    training = Requests(
        *(
            np.concatenate([getattr(batch, f) for batch in batches])
            for f in Requests.__annotations__
        )
    )
    models = {"gbt": SlotTrees().fit(training), "gnn": SlotGraph().fit(training)}
    old = {
        row["world"]: row for row in json.loads((root / "validation.json").read_text())["results"]
    }
    if set(old) != {cfg.key for cfg in validation}:
        raise ValueError("the old evaluation must cover the same six validation traces")

    results = []
    for cfg in validation:
        replay, teacher = load(root, cfg)
        baseline = replay.metrics(replay.release)
        if baseline != old[cfg.key]["baseline"]:
            raise ValueError(f"baseline replay changed for {cfg.key}")
        teacher_score = replay.metrics(teacher)
        if not admissible(baseline, teacher_score):
            raise ValueError(f"teacher service regression for {cfg.key}")
        result = dict(
            world=cfg.key,
            seed=cfg.seed,
            packs=cfg.packs,
            baseline=baseline,
            teacher=teacher_score,
            old={name: old[cfg.key][name] for name in models},
        )
        folder = output / cfg.key
        folder.mkdir(parents=True, exist_ok=True)
        for name, model in models.items():
            score, events = evaluate_slots(replay, model)
            result[name] = dict(score, passes=admissible(baseline, score))
            (folder / f"{name}_slots.jsonl").write_text(
                "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
            )
        print(json.dumps(result), flush=True)
        results.append(result)

    report = dict(
        training_requests=len(training.delay_slots),
        teacher_max_delay_slots=int(training.delay_slots.max()),
        selected=select(results),
        results=results,
    )
    (output / "start_slots.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Selected under the original service gates: {report['selected']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="original Stage 3 reproduction root")
    parser.add_argument("--out", type=Path, default=Path("data/start-slots"))
    args = parser.parse_args()
    run(args.root, args.out)
