"""A city for Simulation v2: roads, anchors, corridors and homes, from configuration.

`config/cities/<name>.yaml` names the city; `scripts/build_city.py` caches its OpenStreetMap
data once (roads.npz, anchors.json, residential.npy in `cache_dir`), so the simulator runs
offline. Adding a city = adding a file; nothing here is city-specific.

Corridors (generated from a seed): e-rickshaw and rider routes from an anchor (metro or rail
station, bus terminal, market) to a neighbourhood 3-5 km away along the road graph (shortest
path). Popularity follows a Zipf law over a random ranking of corridors, scaled by the anchor
kind's weight, so a few corridors are busy and many are quiet.
"""

from __future__ import annotations

import heapq
import json
from dataclasses import dataclass
from functools import cache
from typing import Any

import numpy as np
import yaml

from bg.common.config import project_root

KM_PER_DEG_LAT = 111.0


def km_between(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Equirectangular distance in km (fine at city scale)."""
    lat1, lon1, lat2, lon2 = (np.asarray(x, dtype=float) for x in (lat1, lon1, lat2, lon2))
    k = np.cos(np.radians((lat1 + lat2) / 2.0))
    return KM_PER_DEG_LAT * np.hypot(lat2 - lat1, (lon2 - lon1) * k)


@dataclass
class Corridors:
    off: np.ndarray  # (n_c + 1,) offsets into the flat point arrays
    lat: np.ndarray  # flat polyline points
    lon: np.ndarray
    cum_km: np.ndarray  # flat: km from the corridor start at each point
    length_km: np.ndarray  # (n_c,)
    weight: np.ndarray  # (n_c,) popularity, sums to 1
    anchor: np.ndarray  # (n_c,) anchor index
    mid_lat: np.ndarray
    mid_lon: np.ndarray

    @property
    def n(self) -> int:
        return self.length_km.size

    def position(self, c: np.ndarray, s_km: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Lat/lon at km `s_km` along corridors `c` (vectorised, clamped to the ends)."""
        c = np.asarray(c, dtype=np.int64)
        s = np.clip(np.asarray(s_km, dtype=float), 0.0, self.length_km[c])
        base = self._base[c]
        g = np.searchsorted(self._gcum, base + s, side="right") - 1
        g = np.clip(g, self.off[c], self.off[c + 1] - 2)
        seg = np.maximum(self.cum_km[g + 1] - self.cum_km[g], 1e-9)
        f = np.clip((s - self.cum_km[g]) / seg, 0.0, 1.0)
        return (
            self.lat[g] + f * (self.lat[g + 1] - self.lat[g]),
            self.lon[g] + f * (self.lon[g + 1] - self.lon[g]),
        )

    def finish(self) -> Corridors:
        # global km axis: corridor i occupies [base_i, base_i + length_i]
        lens = self.length_km + 1.0
        self._base = np.concatenate([[0.0], np.cumsum(lens)[:-1]])
        owner = np.repeat(np.arange(self.n), np.diff(self.off))
        self._gcum = self._base[owner] + self.cum_km
        return self


@dataclass
class City:
    name: str
    cfg: dict[str, Any]
    node_lat: np.ndarray
    node_lon: np.ndarray
    adj: list[list[tuple[int, float]]]
    anchors: list[dict[str, Any]]
    residential: np.ndarray  # (n, 3) lat, lon, area m2
    meta: dict[str, Any]

    @property
    def tz_h(self) -> float:
        return float(self.cfg["timezone_offset_hours"])

    def nearest_node(self, lat: float, lon: float) -> int:
        return int(np.argmin(km_between(lat, lon, self.node_lat, self.node_lon)))

    def corridors(self, seed: int, km_min: float, km_max: float, alpha: float) -> Corridors:
        return _corridors(self.name, seed, km_min, km_max, alpha)


def city_cfg(name: str) -> dict[str, Any]:
    p = project_root() / "config" / "cities" / f"{name}.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8"))


@cache
def load_city(name: str) -> City:
    cfg = city_cfg(name)
    d = project_root() / cfg["cache_dir"]
    if not (d / "roads.npz").exists():
        raise FileNotFoundError(f"no cached roads for {name}: run scripts/build_city.py {name}")
    z = np.load(d / "roads.npz")
    n = z["lat"].size
    adj: list[list[tuple[int, float]]] = [[] for _ in range(n)]
    for u, v, km in zip(z["u"].tolist(), z["v"].tolist(), z["km"].tolist(), strict=True):
        adj[u].append((v, km))
        adj[v].append((u, km))
    anchors = json.loads((d / "anchors.json").read_text(encoding="utf-8"))
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    city = City(name, cfg, z["lat"], z["lon"], adj, anchors, np.load(d / "residential.npy"), meta)
    for a in anchors:
        a["node"] = city.nearest_node(a["lat"], a["lon"])
    return city


def _dijkstra(adj, src: int, limit_km: float) -> tuple[dict[int, float], dict[int, int]]:
    dist, prev = {src: 0.0}, {src: -1}
    pq = [(0.0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, np.inf) or d > limit_km:
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist.get(v, np.inf) and nd <= limit_km:
                dist[v], prev[v] = nd, u
                heapq.heappush(pq, (nd, v))
    return dist, prev


@cache
def _corridors(name: str, seed: int, km_min: float, km_max: float, alpha: float) -> Corridors:
    city = load_city(name)
    rng = np.random.default_rng((seed, 7101))
    per = int(city.cfg["corridors"]["per_anchor"])
    kind_w = city.cfg["anchors"]
    off, lat, lon, cum, length, weight, anc = [0], [], [], [], [], [], []
    for ai, a in enumerate(city.anchors):
        dist, prev = _dijkstra(city.adj, a["node"], km_max)
        ring = [v for v, d in dist.items() if km_min <= d <= km_max]
        if not ring:
            continue
        for t in rng.choice(ring, size=min(per, len(ring)), replace=False).tolist():
            path = []
            while t != -1:
                path.append(t)
                t = prev[t]
            path.reverse()
            if len(path) < 2:
                continue
            pl, po = city.node_lat[path], city.node_lon[path]
            seg = km_between(pl[:-1], po[:-1], pl[1:], po[1:])
            c = np.concatenate([[0.0], np.cumsum(seg)])
            lat.append(pl)
            lon.append(po)
            cum.append(c)
            off.append(off[-1] + len(path))
            length.append(c[-1])
            weight.append(float(kind_w.get(a["kind"], 1.0)))
            anc.append(ai)
    n = len(length)
    rank = rng.permutation(n) + 1
    w = np.asarray(weight) * rank ** (-alpha)
    L = np.asarray(length)
    mid = [len(x) // 2 for x in lat]
    return Corridors(
        off=np.asarray(off, dtype=np.int64),
        lat=np.concatenate(lat),
        lon=np.concatenate(lon),
        cum_km=np.concatenate(cum),
        length_km=L,
        weight=w / w.sum(),
        anchor=np.asarray(anc, dtype=np.int32),
        mid_lat=np.array([x[m] for x, m in zip(lat, mid, strict=True)]),
        mid_lon=np.array([x[m] for x, m in zip(lon, mid, strict=True)]),
    ).finish()
