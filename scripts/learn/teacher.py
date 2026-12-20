"""Solve and save independent per-station charging plans."""

import json
import sys
from pathlib import Path

import numpy as np

from bg.learn.expert import Replay
from bg.learn.worlds import Settings


def run(path):
    trace = json.loads(path.read_text())
    cfg = Settings(**trace["settings"])
    replay = Replay(trace)
    start, seconds = replay.solve()
    stats = dict(**replay.benchmark(start), solve_s=seconds, split=cfg.split)
    np.save(path.parent / "teacher.npy", start)
    (path.parent / "teacher.json").write_text(json.dumps(stats, indent=2))
    print(cfg.key, seconds, stats["teacher"])


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        run(Path(arg))
