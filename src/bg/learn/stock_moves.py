"""B7 stock-move advisor (Guardian side). Each night: a station whose stock / forecast
demand for tomorrow is below `lo` gets packs from a station within `max_km` whose ratio is
above `hi`, enough to lift the short one towards 1 without taking the donor below 1.2.
Reads only station stock counts, Guardian's own demand forecast and station positions.
"""

from __future__ import annotations

import numpy as np


def advise(
    stock: np.ndarray,
    demand: np.ndarray,
    lat: np.ndarray,
    lon: np.ndarray,
    lo: float = 0.8,
    hi: float = 1.5,
    max_km: float = 5.0,
) -> list[tuple[int, int, int]]:
    """Returns moves (from station, to station, packs)."""
    stock = stock.astype(float).copy()
    dem = np.maximum(demand.astype(float), 1e-6)
    d = np.hypot(lat[:, None] - lat[None], (lon[:, None] - lon[None]) * 0.877) * 111.0
    moves = []
    for s in np.argsort(stock / dem):
        if stock[s] / dem[s] >= lo:
            break
        for n in np.argsort(d[s]):
            if n == s or d[s, n] > max_km or stock[n] / dem[n] <= hi:
                continue
            give = int(min(np.ceil(dem[s] - stock[s]), np.floor(stock[n] - 1.2 * dem[n])))
            if give <= 0:
                continue
            moves.append((int(n), int(s), give))
            stock[n] -= give
            stock[s] += give
            if stock[s] / dem[s] >= lo:
                break
    return moves
