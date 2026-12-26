"""Session 12 Part A: build the warm-up library (one snapshot per seed and world).

    uv run python scripts/warmup_library.py --days 7 --batteries 10000 12500 \
        --seeds 43 44 45 46 47 48 49 50 51 52 [--jobs 10]

Each snapshot: v4, CRN, stock by demand, 1,852 drivers, 44 stations, Guardian at level 0
(`scheduler.zero_holdback=1`, identical to the baseline) for K days, saved at the end to
data/snapshots/v4_n{packs}_s{seed}_k{K}.pkl. K and the worlds: acceptance log, S12 note 1.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path("data/snapshots")


def path_for(packs: int, seed: int, days: float) -> Path:
    return ROOT / f"v4_n{packs}_s{seed}_k{days:g}.pkl"


def meta_path_for(packs: int, seed: int, days: float) -> Path:
    return path_for(packs, seed, days).with_suffix(".meta.json")


def is_ready(packs: int, seed: int, days: float, drivers: int, stations: int) -> bool:
    pkl, meta_p = path_for(packs, seed, days), meta_path_for(packs, seed, days)
    if not (pkl.exists() and meta_p.exists()):
        return False
    try:
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(meta, dict):
        return False
    expected = {
        "world": "v2",
        "world_version": "v4",
        "policy": "scheduler",
        "crn": True,
        "batteries": packs,
        "seed": seed,
        "drivers": drivers,
        "stations": stations,
    }
    return all(meta.get(k) == v for k, v in expected.items()) and (
        meta.get("days") is not None and float(meta["days"]) == float(days)
    )


def build_one(packs: int, seed: int, days: float, drivers: int, stations: int) -> Path:
    sys.path.insert(0, str(Path(__file__).parent))
    import bg.sim.v2.world as W2
    import sim_v2_run as R

    bs0 = W2.build_shops

    def bs(n, s):  # --stock-by-demand, as in scripts/part1_probe.py
        sh = bs0(n, s)
        sh.stock_mult[:] = 1.0
        return sh

    W2.build_shops = bs
    out = path_for(packs, seed, days)
    meta = R.run(
        "v2",
        "delhi",
        packs,
        days,
        seed,
        "scheduler",
        "2027-02-01",
        None,
        story=False,
        sets=["scheduler.zero_holdback=1"],
        drivers=drivers,
        stations=stations,
        world_version="v4",
        crn=True,
        save_at_day=days,
        save_to=out,
    )
    meta_path_for(packs, seed, days).write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, required=True)
    ap.add_argument("--batteries", type=int, nargs="+", required=True)
    ap.add_argument("--seeds", type=int, nargs="+", required=True)
    ap.add_argument("--drivers", type=int, default=1852)
    ap.add_argument("--stations", type=int, default=44)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--one", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.one:  # worker: one (packs, seed)
        print(build_one(a.batteries[0], a.seeds[0], a.days, a.drivers, a.stations))
        return
    todo = [
        (n, s)
        for n in a.batteries
        for s in a.seeds
        if not is_ready(n, s, a.days, a.drivers, a.stations)
    ]

    def run(job):
        n, s = job
        cmd = [sys.executable, __file__, "--one", "--days", str(a.days), "--batteries", str(n)]
        cmd += ["--seeds", str(s), "--drivers", str(a.drivers), "--stations", str(a.stations)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        print("ok" if r.returncode == 0 else f"FAIL {r.stderr[-400:]}", n, s, flush=True)
        return r.returncode == 0

    with ThreadPoolExecutor(a.jobs) as ex:
        results = list(ex.map(run, todo))
    failed = [job for job, ok in zip(todo, results, strict=True) if not ok]
    if failed:
        print(f"FAILED {len(failed)}/{len(todo)}: {failed}", file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
