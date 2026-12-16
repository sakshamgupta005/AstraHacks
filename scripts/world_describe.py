"""Describe Simulation v2 worlds (stock vs demand, closures, clusters); no stepping.

    python scripts/world_describe.py 1042 2042 3042 4042 5042
Demand per station: from the baseline run in data/sim_v2/report/b<seed>/bots.npz.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

import numpy as np

from bg.common.config import load_params, load_sim_config, project_root
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.v2.world import WorldV2

T0 = datetime(2027, 2, 1, tzinfo=UTC)


def main(seeds: list[int]) -> None:
    cfg, p = load_sim_config(), load_params()
    print(
        "Stock = packs on the shelf at the start; demand = packs handed out per day in "
        "the baseline run (stations with >= 0.5/day)."
    )
    print(
        "| seed | drivers / e-rickshaw share | packs on shelves | stock / daily demand, mean "
        "(min) | stations < 1.0 | closed shop-days | closed days on a shared corridor | "
        "24-h stations stock / demand | busiest station packs/day |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    for sd in seeds:
        w = WorldV2("delhi", cfg, p, BaselinePolicy(p), T0, 5000, sd, story=False)
        inv, n_s = w.inventory, w.stations.n
        stock = np.array(
            [len(inv.ready[s]) + len(inv.charging[s]) + len(inv.waiting[s]) for s in range(n_s)]
        )
        z = np.load(project_root() / "data" / "sim_v2" / "report" / f"b{sd}" / "bots.npz")
        v = z["visits"]
        dem = np.bincount(v[:, 2].astype(int), weights=v[:, 4], minlength=n_s) / 7.0
        used = dem >= 0.5
        ratio = stock[used] / dem[used]
        closed = []
        day0 = w._ld(T0)
        for d in range(day0, day0 + 7):
            w.shops.new_day(d, w.seed)
            closed += [(d, int(s)) for s in np.nonzero(w.shops.closed_today)[0]]
        # corridor overlap: closed stations sharing a main corridor's drivers with another
        # closed station or with its nearest neighbour on the same day
        share = 0
        for d, s in closed:
            cor_s = set(w.drivers.corridor[w.drivers.home == s, 0].tolist())
            others = [x for dd, x in closed if dd == d and x != s]
            for o in others + [int(w.stations.nearest_other[s])]:
                if cor_s & set(w.drivers.corridor[w.drivers.home == o, 0].tolist()):
                    share += 1
                    break
        r24 = stock[w.is24] / np.maximum(dem[w.is24], 1e-9)
        print(
            f"| {sd} | {w.drivers.n} / {np.mean(w.drivers.packs == 2):.2f} | {stock.sum()} | "
            f"{np.mean(ratio):.2f} ({np.min(ratio):.2f}) | {np.sum(ratio < 1.0)} of {used.sum()} | "
            f"{len(closed)} | {share} | {', '.join(f'{x:.2f}' for x in r24)} | {dem.max():.0f} |"
        )


if __name__ == "__main__":
    main([int(x) for x in sys.argv[1:]])
