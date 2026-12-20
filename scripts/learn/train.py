"""Fit both candidates on one shared draw. Validation never updates either checkpoint."""

import json
import sys
import time
from pathlib import Path

import numpy as np
import torch

from bg.learn.value_model import GraphValues, Trees, training


def train(root):
    folders = sorted(
        p.parent
        for p in root.glob("*/*/dataset.json")
        if json.loads(p.read_text())["split"] == "development"
    )
    batch = training(folders)
    print(len(batch.x), np.nansum(batch.targets[:, :, 1], axis=0), flush=True)
    stats = {"train": [str(f.relative_to(root)) for f in folders], "rows": len(batch.x)}
    for name, model in [("gbt", Trees()), ("gnn", GraphValues())]:
        t = time.perf_counter()
        model.fit(batch)
        stats[name] = time.perf_counter() - t
        print(name, stats[name], flush=True)
        if name == "gbt":
            model.save(root / "gbt.json")
        else:
            torch.save(
                dict(
                    state=model.model.state_dict(),
                    mean=torch.tensor(model.mean),
                    std=torch.tensor(model.std),
                ),
                root / "gnn.pt",
            )
    (root / "training.json").write_text(json.dumps(stats, indent=2))


if __name__ == "__main__":
    train(Path(sys.argv[1]))
