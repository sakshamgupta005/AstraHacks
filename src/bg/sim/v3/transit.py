"""World v3 corridors: they start and end at real transit stops.

Stops come from `config/cities/cache/<city>/v3/transit.json` (scripts/build_v3.py): GTFS if
the official feeds were downloaded by hand, otherwise OpenStreetMap route relations. Each
stop's end weight = number of routes serving it x its kind weight (city yaml `v3.kind_weight`,
ASSUMPTION: a metro station carries more riders per route than a bus stop). A corridor's
popularity = start weight + end weight; no random Zipf ranking. The seed only picks which
reachable stops each start connects to (with probability proportional to their weight).
"""

from __future__ import annotations

import json
from functools import cache

import numpy as np

from bg.common.config import project_root
from bg.sim.v2.city import Corridors, _dijkstra, km_between, load_city


@cache
def transit_stops(name: str) -> dict:
    city = load_city(name)
    f = project_root() / city.cfg["cache_dir"] / "v3" / "transit.json"
    if not f.exists():
        raise FileNotFoundError(f"no v3 transit data: run scripts/build_v3.py {name}")
    t = json.loads(f.read_text(encoding="utf-8"))
    kw = city.cfg["v3"]["kind_weight"]
    st = t["stops"]
    lat = np.array([s["lat"] for s in st])
    lon = np.array([s["lon"] for s in st])
    node = np.array([city.nearest_node(a, b) for a, b in zip(lat, lon, strict=True)])
    w = np.array([s["routes"] * float(kw.get(s["kind"], 1.0)) for s in st])
    return {
        "source": t["source"],
        "weight_rule": t["weight"],
        "name": [s["name"] for s in st],
        "kind": [s["kind"] for s in st],
        "routes": np.array([s["routes"] for s in st]),
        "lat": lat,
        "lon": lon,
        "node": node,
        "w": w,
    }


@cache
def corridors_v3(name: str, seed: int, km_min: float, km_max: float) -> Corridors:
    city = load_city(name)
    T = transit_stops(name)
    cfg = city.cfg["v3"]
    rng = np.random.default_rng((seed, 7301))
    per = int(city.cfg["corridors"]["per_anchor"])
    starts = np.argsort(-T["w"], kind="stable")[: int(cfg["start_stops"])]
    by_node: dict[int, list[int]] = {}
    for i, n in enumerate(T["node"].tolist()):
        by_node.setdefault(n, []).append(i)
    off, lat, lon, cum, length, weight, anc = [0], [], [], [], [], [], []
    for a in starts.tolist():
        dist, prev = _dijkstra(city.adj, int(T["node"][a]), km_max)
        cand = [j for n, d in dist.items() if km_min <= d <= km_max for j in by_node.get(n, ())]
        if not cand:
            continue
        p = T["w"][cand] / T["w"][cand].sum()
        for b in rng.choice(cand, size=min(per, len(cand)), replace=False, p=p).tolist():
            t = int(T["node"][b])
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
            weight.append(float(T["w"][a] + T["w"][b]))
            anc.append(a)
    w = np.asarray(weight)
    mid = [len(x) // 2 for x in lat]
    return Corridors(
        off=np.asarray(off, dtype=np.int64),
        lat=np.concatenate(lat),
        lon=np.concatenate(lon),
        cum_km=np.concatenate(cum),
        length_km=np.asarray(length),
        weight=w / w.sum(),
        anchor=np.asarray(anc, dtype=np.int32),  # index into transit_stops(name)
        mid_lat=np.array([x[m] for x, m in zip(lat, mid, strict=True)]),
        mid_lon=np.array([x[m] for x, m in zip(lon, mid, strict=True)]),
    ).finish()
