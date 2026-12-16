"""T1: arrival-time error, habit only vs habit + live drain (harness; uses the truth
day_mult.npy only to label busy days).

    python scripts/t1_arrivals.py data/sim_v2/t12 43 44 ...   (reads s<seed>/)
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np


def one(d: Path) -> dict:
    a, z = np.load(d / "arrivals.npz"), np.load(d / "bots.npz")
    dm = np.load(d / "day_mult.npy")
    v = z["visits"]
    t0 = float(z["start"]) + float(z["tz_s"])
    order = np.lexsort((v[:, 0], v[:, 1]))
    vt, vd = v[order, 0], v[order, 1].astype(int)
    out = {"all": [], "busy": []}
    for drv in np.unique(a["drv"]):
        m = a["drv"] == drv
        tv = vt[vd == drv]
        t = a["t"][m]
        j = np.searchsorted(tv, t, side="right")
        ok = j < len(tv)
        act = np.full(len(t), np.inf)
        act[ok] = (tv[j[ok]] - t[ok]) / 3600.0
        keep = act <= 12.0
        day = (np.floor((t0 + t) / 86400) - np.floor(t0 / 86400)).astype(int)
        day = np.clip(day, 0, len(dm) - 1)
        busy = dm[day, drv] > 1.25
        for k, sel in (("all", keep), ("busy", keep & busy)):
            out[k].append(np.c_[a["habit_h"][m][sel], a["live_h"][m][sel], act[sel]])
    res = {}
    for k, rows in out.items():
        r = np.vstack(rows)
        res[k] = (
            60 * np.mean(np.abs(r[:, 0] - r[:, 2])),
            60 * np.mean(np.abs(r[:, 1] - r[:, 2])),
            len(r),
        )
    return res


def main(root: Path, seeds: list[int]) -> None:
    rs = [one(root / f"s{s}") for s in seeds]
    for k in ("all", "busy"):
        h = np.array([r[k][0] for r in rs])
        lv = np.array([r[k][1] for r in rs])
        n = sum(r[k][2] for r in rs)
        print(
            f"| {k} | {h.mean():.0f} ({h.min():.0f}-{h.max():.0f}) | "
            f"{lv.mean():.0f} ({lv.min():.0f}-{lv.max():.0f}) | {n} |"
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), [int(x) for x in sys.argv[2:]])
