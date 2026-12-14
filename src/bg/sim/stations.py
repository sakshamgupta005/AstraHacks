"""Station generation (jittered grid over Delhi) and per-station shelf inventory."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import yaml

from bg.common.config import Params, project_root


@dataclass
class StationsStatic:
    lat: np.ndarray
    lon: np.ndarray
    zone: list[str]
    shelf_offset_c: np.ndarray
    demand_weight: np.ndarray
    nearest_other: np.ndarray  # index of the closest other station
    n_chargers: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    n_slots: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))

    @property
    def n(self) -> int:
        return self.lat.shape[0]


def _zone(lat: float, lon: float, clat: float, clon: float, r_central: float) -> str:
    dy, dx = lat - clat, lon - clon
    if math.hypot(dx, dy) < r_central:
        return "CENTRAL"
    if abs(dy) >= abs(dx):
        return "NORTH" if dy > 0 else "SOUTH"
    return "EAST" if dx > 0 else "WEST"


def manual_coordinates(n: int) -> dict[int, tuple[float, float]]:
    """Optional real positions from config/stations.yaml: `stations: [{station_id: STN0012,
    lat: .., lon: .., source: "noted manually from Battery Smart app map"}]`. Each entry
    needs a source; stations not listed keep their simulated position."""
    path = project_root() / "config" / "stations.yaml"
    if not path.exists():
        return {}
    out = {}
    for e in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("stations") or []:
        if not e.get("source"):
            raise ValueError(f"config/stations.yaml: {e.get('station_id')} has no source")
        i = int(str(e["station_id"]).removeprefix("STN"))
        if i < n:
            out[i] = (float(e["lat"]), float(e["lon"]))
    return out


def build_stations(n: int, bbox: dict, rng: np.random.Generator, p: Params) -> StationsStatic:
    """Place `n` stations on a jittered grid inside the bounding box."""
    lat0, lat1 = bbox["lat_min"], bbox["lat_max"]
    lon0, lon1 = bbox["lon_min"], bbox["lon_max"]
    aspect = (lon1 - lon0) / (lat1 - lat0)
    cols = max(1, math.ceil(math.sqrt(n * aspect)))
    rows = max(1, math.ceil(n / cols))
    cell_lat, cell_lon = (lat1 - lat0) / rows, (lon1 - lon0) / cols
    r, c = np.divmod(np.arange(n), cols)
    jitter = 0.35  # fraction of a cell; layout detail, not a physical parameter
    lat = lat0 + (r + 0.5 + rng.uniform(-jitter, jitter, n)) * cell_lat
    lon = lon0 + (c + 0.5 + rng.uniform(-jitter, jitter, n)) * cell_lon
    for i, (a, b) in manual_coordinates(n).items():  # after the draws: RNG stream unchanged
        lat[i], lon[i] = a, b

    clat, clon = (lat0 + lat1) / 2, (lon0 + lon1) / 2
    r_central = 0.2 * min(lat1 - lat0, lon1 - lon0)
    zone = [_zone(a, b, clat, clon, r_central) for a, b in zip(lat, lon, strict=True)]

    offset = rng.normal(
        p("stations.shelf_temp_offset_c_mean"), p("stations.shelf_temp_offset_c_sd"), n
    )
    weight = rng.lognormal(0.0, p("stations.demand_weight_sigma"), n)

    d2 = (lat[:, None] - lat[None, :]) ** 2 + (lon[:, None] - lon[None, :]) ** 2
    np.fill_diagonal(d2, np.inf)
    nearest = np.argmin(d2, axis=1) if n > 1 else np.zeros(n, dtype=np.int64)

    return StationsStatic(
        lat=lat,
        lon=lon,
        zone=zone,
        shelf_offset_c=offset,
        demand_weight=weight,
        nearest_other=nearest.astype(np.int32),
    )


class StationInventory:
    """Which packs are where inside each station.

    Dicts are used as insertion-ordered sets: the first key is the oldest entry, so
    FIFO handout is `next(iter(ready[s]))` and removal of any pack is O(1).
    - waiting:  returned packs not on a charger and not ready
    - charging: packs on a charger
    - ready:    packs that finished charging (ordered by when they became ready)
    """

    def __init__(self, n_stations: int, n_chargers: np.ndarray):
        self.waiting: list[dict[int, None]] = [{} for _ in range(n_stations)]
        self.charging: list[dict[int, None]] = [{} for _ in range(n_stations)]
        self.ready: list[dict[int, None]] = [{} for _ in range(n_stations)]
        self.free_chargers: list[list[int]] = [list(range(int(k) - 1, -1, -1)) for k in n_chargers]

    def remove(self, s: int, b: int) -> None:
        for group in (self.waiting[s], self.charging[s], self.ready[s]):
            group.pop(b, None)

    def stock(self, s: int) -> int:
        return len(self.waiting[s]) + len(self.charging[s]) + len(self.ready[s])
