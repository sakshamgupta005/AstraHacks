"""Run one paired arm per process through the unmodified Part 1 evaluation probe."""

import argparse
import contextlib
import io
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scripts import part1_probe as probe

from bg.learn.worlds import Settings
from bg.sim.policies.baseline import BaselinePolicy


class History(BaselinePolicy):
    def __init__(self, params):
        super().__init__(params)
        self.swaps = []
        self.stock = []

    def on_swap(self, world, station, now, driver, soc_in, b_in):
        self.swaps.append((int(station), int(now.timestamp())))

    def plan_charging(self, world, now):
        self.stock.append([len(r) for r in world.inventory.ready])
        return super().plan_charging(world, now)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "arm",
        choices=[
            "baseline",
            "rule",
            "teacher",
            "clone",
            "clone_lock",
            "trees",
            "trees_lock",
            "graph",
            "graph_lock",
        ],
    )
    ap.add_argument("seed", type=int)
    ap.add_argument("--root", type=Path, default=Path("data/closed"))
    ap.add_argument("--tick", type=int, default=300)
    ap.add_argument("--days", type=int, default=2)
    a = ap.parse_args()
    cfg = Settings(a.seed)
    folder = a.root / str(a.seed)
    out = folder / a.arm

    def check_settings(path):
        stats = json.loads(path.read_text())
        if (stats["seed"], stats["days"], stats["tick"]) != (a.seed, a.days, a.tick):
            raise ValueError("Use a separate root for a different world or tick")

    if a.arm != "baseline":
        check_settings(folder / "baseline/result.json")
    if (out / "result.json").exists():
        check_settings(out / "result.json")
        return
    if (out / "meta.json").exists():
        raise RuntimeError(f"Incomplete output {out}")
    start = time.monotonic()
    config = probe.R.load_sim_config()
    config["modes"]["fast_forward"]["tick_s"] = a.tick
    base = a.arm == "baseline"
    policy = "baseline" if base else "scheduler"
    command = [
        "probe",
        "--policy",
        policy,
        "--level",
        "4",
        "--nudges",
        "off" if a.arm == "teacher" else "full",
        "--seed",
        str(cfg.seed),
        "--batteries",
        str(cfg.packs),
        "--drivers",
        str(cfg.drivers),
        "--stations",
        str(cfg.stations),
        "--days",
        str(a.days),
        "--stock-by-demand",
        "--out",
        str(out),
    ]

    def build(params):
        nonlocal agent
        if base:
            agent = History(params)
        else:
            from bg.learn.closed import Controller

            agent = Controller(params, a.arm, folder)
        return agent

    agent = None
    with (
        patch.object(probe.R, "BaselinePolicy" if base else "OvernightScheduler", build),
        patch.object(probe.R, "load_sim_config", lambda: config),
        patch.object(sys, "argv", command),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        probe.main()
    if base:
        np.savez_compressed(out / "history.npz", swaps=agent.swaps, stock=agent.stock)
        stats = {}
    else:
        stats = agent.export(out)
    m = json.loads((out / "meta.json").read_text())
    stats.update(
        tick=a.tick,
        days=a.days,
        seed=a.seed,
        arm=a.arm,
        seconds=round(time.monotonic() - start, 2),
        wear=m["truth_wear"],
        failed=m["probe"]["failed_visits"],
        partial=m["partial_swaps"],
    )
    (out / "result.json").write_text(json.dumps(stats))
    print(stats, flush=True)


if __name__ == "__main__":
    main()
