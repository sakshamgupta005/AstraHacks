"""Evaluate a single frozen checkpoint on paired validation clusters."""

import json
import sys
import time
from pathlib import Path

import torch

from bg.learn.expert import Replay
from bg.learn.validation import accuracy, admissible, evaluate, select
from bg.learn.value_model import GraphValues, Trees, graph_net, read
from bg.learn.worlds import Settings


def run(root):
    torch.set_num_threads(1)
    gnn = GraphValues()
    checkpoint = torch.load(root / "gnn.pt", weights_only=True)
    gnn.model = graph_net()
    gnn.model.load_state_dict(checkpoint["state"])
    gnn.model.eval()
    gnn.mean = checkpoint["mean"].numpy()
    gnn.std = checkpoint["std"].numpy()
    trees = Trees.load(root / "gbt.json")
    rows = []
    for path in sorted(root.glob("*/*/dataset.json")):
        meta = json.loads(path.read_text())
        cfg = Settings(**meta["settings"])
        if cfg.split != "validation":
            continue
        folder = path.parent
        batch = read(folder, "validation")
        r = Replay(json.loads((folder / "trace.json").read_text()))
        result = dict(world=cfg.key, baseline=r.metrics(r.release))
        for name, model in (("gbt", trees), ("gnn", gnn)):
            t0 = time.perf_counter()
            score = accuracy(model, batch)
            stats, traces = evaluate(r, model)
            result[name] = dict(
                **stats,
                **score,
                passes=admissible(result["baseline"], stats),
                seconds=time.perf_counter() - t0,
            )
            (folder / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in traces))
        print(result, flush=True)
        rows.append(result)
    if not rows:
        raise ValueError("missing validation datasets")
    output = dict(results=rows, selected=select(rows))
    (root / "validation.json").write_text(json.dumps(output, indent=2))
    print(output["selected"])


if __name__ == "__main__":
    run(Path(sys.argv[1]))
