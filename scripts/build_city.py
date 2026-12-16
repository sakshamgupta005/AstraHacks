"""Download and cache one city's OpenStreetMap data for Simulation v2 (run once; ODbL).

    python scripts/build_city.py delhi        # reads config/cities/delhi.yaml

Writes to the city's cache_dir (committed, so the simulator runs offline):
- roads.npz: simplified drivable graph (node lat/lon, undirected edges with length in km),
  largest connected component, roads matching `road_filter`;
- anchors.json: metro and rail stations, bus terminals and markets (name, kind, lat, lon);
- residential.npy: centroids of residential land-use areas (lat, lon, area m2).
Needs osmnx (geo extra). Data (c) OpenStreetMap contributors, ODbL 1.0.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]


def main(city: str) -> None:
    import osmnx as ox

    cfg = yaml.safe_load((ROOT / "config" / "cities" / f"{city}.yaml").read_text(encoding="utf-8"))
    out = ROOT / cfg["cache_dir"]
    out.mkdir(parents=True, exist_ok=True)
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(ROOT / "data" / "osm_cache")
    ox.settings.requests_timeout = 300

    G = ox.graph_from_place(cfg["osm_place"], custom_filter=cfg["road_filter"], simplify=True)
    G = ox.truncate.largest_component(G, strongly=False)
    G = ox.convert.to_undirected(G)
    nodes = list(G.nodes)
    idx = {n: i for i, n in enumerate(nodes)}
    lat = np.array([G.nodes[n]["y"] for n in nodes])
    lon = np.array([G.nodes[n]["x"] for n in nodes])
    best: dict[tuple[int, int], float] = {}
    for u, v, d in G.edges(data=True):
        a, b = sorted((idx[u], idx[v]))
        if a != b:
            km = float(d.get("length", 0.0)) / 1000.0
            best[(a, b)] = min(best.get((a, b), km), km)
    e = np.array(list(best.keys()), dtype=np.int32)
    np.savez_compressed(
        out / "roads.npz", lat=lat, lon=lon, u=e[:, 0], v=e[:, 1], km=np.array(list(best.values()))
    )

    tags = {
        "railway": ["station", "halt"],
        "station": ["subway", "light_rail"],
        "amenity": ["bus_station", "marketplace"],
        "landuse": ["retail"],
        "shop": ["mall"],
    }
    f = ox.features_from_place(cfg["osm_place"], tags=tags)
    anchors = []
    for _, r in f.iterrows():
        g = r.geometry.centroid
        name = r.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        if r.get("station") in ("subway", "light_rail") or "metro" in name.lower():
            kind = "metro"
        elif r.get("railway") in ("station", "halt"):
            kind = "rail"
        elif r.get("amenity") == "bus_station":
            kind = "bus_terminal"
        else:
            kind = "market"
        anchors.append(
            {"name": name.strip(), "kind": kind, "lat": round(g.y, 6), "lon": round(g.x, 6)}
        )
    seen, uniq = set(), []
    for a in anchors:  # one anchor per name and kind
        k = (a["name"].lower(), a["kind"])
        if k not in seen:
            seen.add(k)
            uniq.append(a)
    (out / "anchors.json").write_text(
        json.dumps(uniq, indent=0, ensure_ascii=False), encoding="utf-8"
    )

    res = ox.features_from_place(cfg["osm_place"], tags={"landuse": "residential"})
    res = res[res.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]
    area = res.to_crs(3857).geometry.area.to_numpy()
    cen = res.geometry.centroid
    np.save(out / "residential.npy", np.column_stack([cen.y.to_numpy(), cen.x.to_numpy(), area]))

    meta = {
        "city": city,
        "downloaded": date.today().isoformat(),
        "source": "OpenStreetMap via osmnx (Overpass API, Nominatim)",
        "licence": "ODbL 1.0, (c) OpenStreetMap contributors",
        "road_filter": cfg["road_filter"],
        "nodes": int(lat.size),
        "edges": int(e.shape[0]),
        "road_km": round(float(sum(best.values())), 1),
        "anchors": {
            k: sum(a["kind"] == k for a in uniq)
            for k in ("metro", "rail", "bus_terminal", "market")
        },
        "residential_areas": int(len(res)),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(json.dumps(meta))


if __name__ == "__main__":
    main(sys.argv[1])
