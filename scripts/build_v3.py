"""Build the World v3 inputs for one city (run once; network for the OSM parts).

    uv run python scripts/build_v3.py delhi

Writes:
- config/cities/cache/<city>/v3/boundary.geojson: city boundary (OSM, Nominatim), ODbL;
- config/cities/cache/<city>/v3/transit.json: transit stops with the number of routes that
  serve each (GTFS in data/external/transit/ if present, else OSM route relations), ODbL;
- config/cities/cache/<city>/v3/osm_swap.json: OSM battery-swap stations (cross-check);
- data/external/stations/battery_smart_stations_clean.csv: the user-supplied station list,
  cleaned (raw file untouched; not committed: Google Maps listings);
- config/cities/cache/<city>/v3/build_report.json: counts for the session report.
"""

from __future__ import annotations

import csv
import json
import sys
import zipfile
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from bg.sim.v2.city import km_between  # noqa: E402

RAW = ROOT / "data/external/stations/battery_smart_stations.csv"
CLEAN = ROOT / "data/external/stations/battery_smart_stations_clean.csv"  # set per city
CITY = "delhi"
TRANSIT = ROOT / "data/external/transit"
OVERPASS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
UA = {"User-Agent": "battery-guardian-research/0.1 (offline cache build)"}
DUP_M, MATCH_M, STOP_MERGE_M = 30.0, 100.0, 80.0
# Listings dropped by hand (Session 10): same shop listed twice at different coordinates;
# keep the one inside the address's locality (OSM Nominatim, 2026-12-20).
DROP = {
    "ChIJi65gdwnhDDkRC3naztycUE0": "duplicate of ChIJwYRJvaPhDDkRDrKZumWarrE (F-23/24 "
    "Dakshinpuri, 110062); this point is 1.50 km from the 110062 centroid and 1.01 km from "
    "Dakshinpuri, the kept one 0.13 and 0.43 km",
}
ALIASES = {
    "name": ("name", "title", "station_name"),
    "lat": ("lat", "latitude", "y"),
    "lon": ("lon", "lng", "long", "longitude", "x"),
    "address": ("address", "addr", "full_address"),
    "source": ("source", "src"),
}


def overpass(q: str) -> dict:
    import time

    err = None
    for url in (*OVERPASS, *OVERPASS):
        try:
            r = requests.post(url, data={"data": q}, headers=UA, timeout=900)
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            err = e
            time.sleep(20)
    raise SystemExit(f"Overpass unavailable: {err}")


def boundary(city_cfg: dict, out: Path):
    import osmnx as ox
    from shapely.geometry import mapping, shape

    f = out / "boundary.geojson"
    if not f.exists():
        g = ox.geocode_to_gdf(city_cfg["osm_place"]).geometry.iloc[0].simplify(0.0005)
        f.write_text(json.dumps({"type": "Feature", "geometry": mapping(g)}), encoding="utf-8")
    return shape(json.loads(f.read_text(encoding="utf-8"))["geometry"])


def clean_stations(poly) -> dict:
    from shapely.geometry import Point

    with RAW.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    cols = {c.lower(): c for c in rows[0]}
    pick = {k: next((cols[a] for a in al if a in cols), None) for k, al in ALIASES.items()}
    if not (pick["lat"] and pick["lon"]):
        raise SystemExit(f"{RAW.name}: no lat/lon columns in {list(rows[0])}")
    recs = []
    for r in rows:
        try:
            lat, lon = float(r[pick["lat"]]), float(r[pick["lon"]])
        except ValueError:
            continue
        rec = {k: (r[pick[k]] if pick[k] else "") for k in ("name", "address", "source")}
        rec.update(lat=lat, lon=lon)
        for extra in ("district", "operator", "role", "station_id"):
            rec[extra] = r.get(extra, "")
        recs.append(rec)
    n_raw = len(recs)
    recs = [r for r in recs if r["station_id"] not in DROP]
    keep, dups = [], 0
    for r in recs:  # drop duplicates within DUP_M (first listing kept)
        if any(km_between(r["lat"], r["lon"], k["lat"], k["lon"]) * 1000 < DUP_M for k in keep):
            dups += 1
            continue
        keep.append(r)
    inside = [r for r in keep if poly.contains(Point(r["lon"], r["lat"]))]
    with CLEAN.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(inside[0]))
        w.writeheader()
        w.writerows(inside)
    by_d: dict[str, int] = defaultdict(int)
    for r in inside:
        by_d[r["district"] or "unknown"] += 1
    roles: dict[str, int] = defaultdict(int)
    for r in inside:
        roles[r["role"] or "unknown"] += 1
    return {
        "raw": n_raw,
        "dropped_by_hand": DROP,
        "duplicates_dropped_30m": dups,
        "outside_boundary_dropped": len(keep) - len(inside),
        "kept": len(inside),
        "by_role": dict(roles),
        "by_district": dict(sorted(by_d.items(), key=lambda x: -x[1])),
        "columns_mapped": pick,
    }


def osm_cross_check(poly, out: Path) -> dict:
    s, w, n, e = poly.bounds[1], poly.bounds[0], poly.bounds[3], poly.bounds[2]
    f = out / "osm_swap.json"
    if not f.exists():
        bb = f"({s},{w},{n},{e})"
        q = f"""[out:json][timeout:300];
(nwr["amenity"="charging_station"]["charging_station:battery_swapping"="yes"]{bb};
 nwr["brand"~"Battery Smart",i]{bb}; nwr["operator"~"Battery Smart",i]{bb};
 nwr["name"~"Battery Smart",i]{bb};);
out center tags;"""
        els = overpass(q)["elements"]
        pts = [
            {
                "id": f"{x['type']}/{x['id']}",
                "lat": x.get("lat", x.get("center", {}).get("lat")),
                "lon": x.get("lon", x.get("center", {}).get("lon")),
                "name": x.get("tags", {}).get("name", ""),
            }
            for x in els
        ]
        f.write_text(json.dumps(pts, indent=0), encoding="utf-8")
    pts = json.loads(f.read_text(encoding="utf-8"))
    with CLEAN.open(encoding="utf-8") as fh:
        ours = [r for r in csv.DictReader(fh) if r["role"] != "competitor"]
    match = 0
    for r in ours:
        if (
            pts
            and (
                km_between(
                    float(r["lat"]),
                    float(r["lon"]),
                    [p["lat"] for p in pts],
                    [p["lon"] for p in pts],
                )
                * 1000
                <= MATCH_M
            ).any()
        ):
            match += 1
    return {"osm_points": len(pts), "list_stations": len(ours), "matched_within_100m": match}


def _merge_stops(stops: list[dict]) -> list[dict]:
    """Platforms and stop positions of one stop are separate OSM nodes: merge same-kind
    stops within STOP_MERGE_M, uniting their route sets."""
    out: list[dict] = []
    for s in sorted(stops, key=lambda x: -len(x["routes"])):
        hit = next(
            (
                o
                for o in out
                if o["kind"] == s["kind"]
                and km_between(s["lat"], s["lon"], o["lat"], o["lon"]) * 1000 < STOP_MERGE_M
            ),
            None,
        )
        if hit:
            hit["routes"] |= s["routes"]
            hit["name"] = hit["name"] or s["name"]
        else:
            out.append({**s, "routes": set(s["routes"])})
    return out


def transit_gtfs() -> tuple[list[dict], str] | None:
    """GTFS feeds placed by hand in data/external/transit/<feed>/ (or <feed>.zip)."""
    feeds = []
    for kind, names in (("metro", ("dmrc", "DMRC_GTFS")), ("bus", ("dtc", "GTFS"))):
        for nm in names:
            d, z = TRANSIT / nm, TRANSIT / f"{nm}.zip"
            if (d / "stops.txt").exists() or z.exists():
                feeds.append((kind, d if d.exists() else z))
                break
    if not feeds:
        return None

    def read(src: Path, name: str) -> list[dict]:
        if src.suffix == ".zip":
            with zipfile.ZipFile(src) as zf, zf.open(name) as fh:
                return list(csv.DictReader(line.decode("utf-8-sig") for line in fh))
        with (src / name).open(encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))

    stops = []
    for kind, src in feeds:
        st = {r["stop_id"]: r for r in read(src, "stops.txt")}
        trip_route = {r["trip_id"]: r["route_id"] for r in read(src, "trips.txt")}
        routes: dict[str, set] = defaultdict(set)
        for r in read(src, "stop_times.txt"):
            routes[r["stop_id"]].add(trip_route.get(r["trip_id"]))
        for sid, r in st.items():
            stops.append(
                {
                    "name": r.get("stop_name", ""),
                    "kind": kind,
                    "lat": float(r["stop_lat"]),
                    "lon": float(r["stop_lon"]),
                    "routes": {x for x in routes.get(sid, ()) if x},
                }
            )
    return stops, "GTFS (" + ", ".join(str(s.relative_to(ROOT)) for _, s in feeds) + ")"


def transit_osm(poly) -> tuple[list[dict], str]:
    s, w, n, e = poly.bounds[1], poly.bounds[0], poly.bounds[3], poly.bounds[2]
    q = f"""[out:json][timeout:900];
rel["type"="route"]["route"~"^(bus|subway|light_rail|monorail)$"]({s},{w},{n},{e})->.r;
.r out body;
node(r.r);
out body;"""
    raw = TRANSIT / f"osm_routes_{CITY}.json"  # raw Overpass answer, cached (ODbL)
    if not raw.exists():
        TRANSIT.mkdir(parents=True, exist_ok=True)
        raw.write_text(json.dumps(overpass(q)), encoding="utf-8")
    els = json.loads(raw.read_text(encoding="utf-8"))["elements"]
    rels = [x for x in els if x["type"] == "relation"]
    nodes = {x["id"]: x for x in els if x["type"] == "node"}
    stops: dict[int, dict] = {}
    for r in rels:
        kind = "bus" if r["tags"].get("route") == "bus" else "metro"
        for m in r.get("members", []):
            if m["type"] != "node" or m["ref"] not in nodes:
                continue
            nd = nodes[m["ref"]]
            st = stops.setdefault(
                m["ref"],
                {
                    "name": nd.get("tags", {}).get("name", ""),
                    "kind": kind,
                    "lat": nd["lat"],
                    "lon": nd["lon"],
                    "routes": set(),
                },
            )
            st["routes"].add(r["id"])
    return list(stops.values()), f"OpenStreetMap route relations ({len(rels)} bus/metro routes)"


ANCHOR_TAGS = {
    "market": ['nwr["amenity"="marketplace"]', 'nwr["shop"="mall"]', 'nwr["landuse"="retail"]'],
    "office": ['nwr["office"]', 'nwr["landuse"="commercial"]'],
    "industrial": ['nwr["landuse"="industrial"]'],
    "residential": ['nwr["landuse"="residential"]'],
}
ANCHOR_CELL = 0.005  # degrees (~0.5 km): anchors are counted per cell, one point per cell


def anchors_osm(poly, kinds: list[str]) -> list[dict]:
    """Demand anchors that are not transit stops (Session 11, Gurugram fix): markets, offices,
    industrial and residential areas from OSM, counted per ~0.5 km cell; a cell's count
    plays the role of "routes" (its weight before the kind weight)."""
    s, w, n, e = poly.bounds[1], poly.bounds[0], poly.bounds[3], poly.bounds[2]
    raw = TRANSIT / f"osm_anchors_{CITY}.json"
    if not raw.exists():
        parts = "".join(f"{t}({s},{w},{n},{e});" for k in kinds for t in ANCHOR_TAGS[k])
        TRANSIT.mkdir(parents=True, exist_ok=True)
        raw.write_text(
            json.dumps(overpass(f"[out:json][timeout:600];({parts});out tags center;")),
            encoding="utf-8",
        )
    cells: dict[tuple, dict] = {}
    for x in json.loads(raw.read_text(encoding="utf-8"))["elements"]:
        tg = x.get("tags", {})
        la, lo = (x["lat"], x["lon"]) if "lat" in x else (x["center"]["lat"], x["center"]["lon"])
        lu = tg.get("landuse")
        kind = (
            "market"
            if tg.get("amenity") == "marketplace" or tg.get("shop") == "mall" or lu == "retail"
            else "office"
            if "office" in tg or lu == "commercial"
            else lu
        )
        if kind not in kinds:
            continue
        key = (kind, round(la / ANCHOR_CELL), round(lo / ANCHOR_CELL))
        c = cells.setdefault(key, {"name": "", "kind": kind, "lat": la, "lon": lo, "routes": set()})
        c["routes"].add(x["id"])
    return list(cells.values())


def main(city: str) -> None:
    global CLEAN, CITY
    cfg = yaml.safe_load((ROOT / "config/cities" / f"{city}.yaml").read_text(encoding="utf-8"))
    out = ROOT / cfg["cache_dir"] / "v3"
    out.mkdir(parents=True, exist_ok=True)
    CLEAN, CITY = ROOT / cfg["v3"]["stations_csv"], city
    poly = boundary(cfg, out)
    rep: dict = {"built": str(date.today())}
    if RAW.exists():
        rep["stations"] = clean_stations(poly)
        rep["osm_cross_check"] = osm_cross_check(poly, out)
    else:
        rep["stations"] = f"missing {RAW.relative_to(ROOT)}"
    g = transit_gtfs()
    stops, src = g if g else transit_osm(poly)
    from shapely.geometry import Point

    stops = _merge_stops(stops)
    kinds = cfg["v3"].get("anchors") or []
    if kinds:
        stops += anchors_osm(poly, kinds)
        src += f" + OSM demand anchors ({', '.join(kinds)})"
    stops = [s for s in stops if s["routes"] and poly.contains(Point(s["lon"], s["lat"]))]
    (out / "transit.json").write_text(
        json.dumps(
            {
                "source": src,
                "weight": "number of routes serving the stop (no station-level ridership found)",
                "accessed": str(date.today()),
                "stops": [{**s, "routes": len(s["routes"])} for s in stops],
            }
        ),
        encoding="utf-8",
    )
    rk = defaultdict(int)
    for s in stops:
        rk[s["kind"]] += 1
    rep["transit"] = {
        "source": src,
        "stops": dict(rk),
        "routes_per_stop_median": float(np.median([len(s["routes"]) for s in stops])),
        "gtfs_urls_if_blocked": [
            "https://delhi.transportstack.in/ (formerly otd.delhi.gov.in): Static GTFS, DMRC and "
            "DTC/cluster bus; needs a free registration key. Unzip to data/external/transit/dmrc/ "
            "and data/external/transit/dtc/ (stops.txt, trips.txt, stop_times.txt), then rerun.",
        ],
    }
    (out / "build_report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "delhi")
