"""Safety shield (pipeline step 4): a fast forward check over the next H hours. If the
proposed plan leaves a station below its protection floor, add the minimum extra charging
from waiting packs (fullest first, on free chargers). The shield only ADDS charging, so it
can never make service worse than the plan it checks."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StationView:
    """Observable state of one station at this step."""

    full: int  # packs ready and full now
    soon: int  # packs charging that will be full within the horizon
    waiting: list[tuple[int, float]]  # (pack, charge %) not on a charger
    free_chargers: int


def hours_to_full(soc: float, full: float, c_rate: float) -> float:
    return max(full - soc, 0.0) / 100.0 / c_rate


def shield_station(
    st: StationView, need: float, planned: set[int], full: float, c_rate: float, horizon_h: float
) -> list[int]:
    """Packs to start now so full + soon + planned-and-in-time >= need (rounded up)."""
    supply = st.full + st.soon
    supply += sum(
        1 for b, soc in st.waiting if b in planned and hours_to_full(soc, full, c_rate) <= horizon_h
    )
    gap = int(-(-(need - supply) // 1)) if need > supply else 0
    free = st.free_chargers - sum(1 for b, _ in st.waiting if b in planned)
    add: list[int] = []
    for b, soc in sorted(st.waiting, key=lambda x: -x[1]):
        if gap <= 0 or free <= 0:
            break
        if b in planned or hours_to_full(soc, full, c_rate) > horizon_h:
            continue
        add.append(b)
        gap -= 1
        free -= 1
    return add
