"""Two-year fleet projection (Session 8, section 7). A projection from simulated
percentages, not a simulated two years.

    python scripts/projection.py <b5_summary.json>
The summary gives, over the report seeds, Guardian's wear cut (min / mean / max, %), the
share of the ceiling, and coins per driver-day. Every fleet input is a low / mid / high
assumption below.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ASSUME = {  # low / mid / high, all assumptions
    "fleet_packs": (30_000, 60_000, 100_000),
    "pack_cost_rupees": (16_000, 20_000, 24_000),
    "pack_life_years": (2.5, 3.0, 3.5),  # baseline, to 80 % SoH
    "drivers_per_pack": (0.18, 0.2, 0.22),  # simulated Delhi world: 1,000 drivers / 5,000 packs
    "rupees_per_coin": (0.04, 0.0476, 0.06),  # company cost of one coin (ADR 013 mix)
}
YEARS = 2.0


def project(cut: float, coins_dd: float, k: int) -> dict:
    a = {n: v[k] for n, v in ASSUME.items()}
    pack_years = a["fleet_packs"] * YEARS * cut / 100.0  # life consumed that is avoided
    not_replaced = pack_years / a["pack_life_years"]
    saved = not_replaced * a["pack_cost_rupees"]
    coin_cost = (
        coins_dd * a["rupees_per_coin"] * a["drivers_per_pack"] * a["fleet_packs"] * 365 * YEARS
    )
    return {
        "pack_years_saved": pack_years,
        "packs_not_replaced": not_replaced,
        "saved_rupees": saved,
        "coin_rupees": coin_cost,
        "net_rupees": saved - coin_cost,
    }


def main(path: str) -> None:
    s = json.loads(Path(path).read_text(encoding="utf-8"))
    print(
        "| wear cut | fleet assumptions | pack-years saved | packs not replaced | INR saved | "
        "coin cost | net (INR crore) |"
    )
    print("|---|---|---|---|---|---|---|")
    for lab, cut in (("min", s["cut_min"]), ("mean", s["cut_mean"]), ("max", s["cut_max"])):
        for k, kl in enumerate(("low", "mid", "high")):
            r = project(cut, s["coins_dd"], k)
            print(
                f"| {lab} {cut:.1f} % | {kl} | {r['pack_years_saved']:,.0f} | "
                f"{r['packs_not_replaced']:,.0f} | {r['saved_rupees'] / 1e7:.1f} cr | "
                f"{r['coin_rupees'] / 1e7:.2f} cr | {r['net_rupees'] / 1e7:.1f} |"
            )
    print(
        f"\nShare of the ceiling (avoidable wear removed): {s['ceiling_share']:.0f} % "
        f"(ceiling wear cut {s['ceiling']:.1f} %)."
    )


if __name__ == "__main__":
    main(sys.argv[1])
