# ruff: noqa: E501
"""World v3 sanity report: build a v3 world (no stepping) and print what it is made of.

    uv run python scripts/v3_report.py [seed] [packs]

Prints station counts (real / filled), the traffic factor by hour, corridor sources, and
the busiest and quietest 10 stations by demand weight with their nearest transit anchors.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

import numpy as np

from bg.common.config import load_params, load_sim_config
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.v2.city import km_between
from bg.sim.v3.transit import transit_stops
from bg.sim.v3.world import WorldV3

T0 = datetime(2027, 2, 1, tzinfo=UTC)


def main(seed: int, packs: int) -> None:
    cfg, p = load_sim_config(), load_params()
    cfg["world"]["n_drivers"], cfg["world"]["n_stations"] = 1852, 44  # N_min world (ADR 025)
    w = WorldV3("delhi", cfg, p, BaselinePolicy(p), T0, packs, seed, story=False)
    st, T = w.stations, transit_stops("delhi")
    k = w.v3_sites["kind"]
    print(
        f"seed {seed}, {packs} packs: {st.n} stations, real {k.count('real')}, filled {k.count('filled')}"
    )
    print(
        f"corridors: {w.cor.n}, ends at transit stops; {T['source']}; weight = {T['weight_rule']}"
    )
    tr = w.traffic
    print("\ntraffic factor vs day-average speed (Wednesday, Sunday) by local hour:")
    print("| hour | " + " | ".join(f"{h:02d}" for h in range(0, 24, 2)) + " |")
    print("|---|" + "---|" * 12)
    for nm, d in (("Wed", 2), ("Sun", 6)):
        print(
            f"| {nm} | "
            + " | ".join(f"{tr.raw(d, h) / tr.mean_day:.2f}" for h in range(0, 24, 2))
            + " |"
        )
    dw = st.demand_weight / st.demand_weight.sum()
    order = np.argsort(-dw)
    print(
        "\n| rank | station (row in cleaned list, district) | share of demand | nearest transit anchor | km | routes |"
    )
    print("|---|---|---|---|---|---|")
    for lab, idx in (("busiest", order[:10]), ("quietest", order[-10:])):
        for r, s in enumerate(idx):
            d = km_between(st.lat[s], st.lon[s], T["lat"], T["lon"])
            j = int(np.argmin(d))
            nm = w.v3_sites["label"][s]
            print(
                f"| {lab} {r + 1} | {nm} | {100 * dw[s]:.2f} % | {T['name'][j] or '(unnamed)'} "
                f"({T['kind'][j]}) | {d[j]:.2f} | {T['routes'][j]} |"
            )


if __name__ == "__main__":
    a = sys.argv[1:]
    main(int(a[0]) if a else 43, int(a[1]) if len(a) > 1 else 8000)
