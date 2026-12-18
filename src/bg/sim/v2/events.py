"""Events framework: shop closure, power cut, road blockage/jam, demand surge.

Each event is planned (announced ahead) or a surprise. `affected(world, ev)` returns the
affected set: the station(s) or road, the 2-3 nearest open alternatives, and the drivers
whose habits use them (registered station, or main/backup corridor passing within
`radius_km`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np

from bg.sim.v2.city import km_between

KINDS = ("shop_closure", "power_cut", "road_blockage", "road_jam", "demand_surge", "rain")


@dataclass
class Event:
    kind: str
    start: datetime
    end: datetime
    planned: bool
    station: int = -1  # shop_closure, power_cut
    lat: float = float("nan")  # road events and demand surges: centre point
    lon: float = float("nan")
    radius_km: float = 0.5
    magnitude: float = 1.0  # jam: speed factor; surge: km factor
    announced_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown event kind {self.kind}")

    def active(self, ts: datetime) -> bool:
        return self.start <= ts < self.end


def _corridor_near(world, lat: float, lon: float, r_km: float) -> np.ndarray:
    """Corridors with any point within r_km of (lat, lon)."""
    cor = world.cor
    d = km_between(lat, lon, cor.lat, cor.lon)
    owner = np.repeat(np.arange(cor.n), np.diff(cor.off))
    return np.unique(owner[d <= r_km])


def affected(world, ev: Event, n_alt: int = 3) -> dict:
    st_lat, st_lon = world.stations.lat, world.stations.lon
    d = world.drivers
    if ev.station >= 0:
        lat, lon = float(st_lat[ev.station]), float(st_lon[ev.station])
        stations = [ev.station]
    else:
        lat, lon = ev.lat, ev.lon
        dist = km_between(lat, lon, st_lat, st_lon)
        stations = np.nonzero(dist <= ev.radius_km)[0].tolist()
    dist = km_between(lat, lon, st_lat, st_lon)
    order = [int(s) for s in np.argsort(dist) if int(s) not in stations]
    alts = order[:n_alt]
    cors = _corridor_near(world, lat, lon, max(ev.radius_km, 0.3))
    uses_cor = np.isin(d.corridor, cors).any(axis=1)
    uses_st = np.isin(d.home, stations) if stations else np.zeros(d.n, dtype=bool)
    drivers = np.nonzero(uses_cor | uses_st)[0]
    return {
        "kind": ev.kind,
        "planned": ev.planned,
        "stations": [int(s) for s in stations],
        "alternatives": alts,
        "corridors": [int(c) for c in cors],
        "drivers": drivers.astype(int).tolist(),
    }
