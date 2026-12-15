"""Districts for the live map: polygons from `config/districts.geojson`, point-in-polygon
lookup (vectorised ray casting; works for any GeoJSON Polygon/MultiPolygon).

The shipped file holds Delhi's 13 districts from OpenStreetMap (ODbL, "© OpenStreetMap
contributors"; scripts/build_districts.py, docs/data-sources.md) plus a catch-all
"Outside Delhi (NCR)" for the rest of the simulator's bbox. `python -m bg.geo.districts`
writes the old 4 x 3 grid of "simulation zones" instead (fallback, not real boundaries).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache

import numpy as np

from bg.common.config import load_sim_config, project_root


@dataclass(frozen=True)
class Districts:
    names: list[str]
    labels: list[str]
    rings: list[list[np.ndarray]]  # per district: outer rings (lon, lat) arrays
    bboxes: np.ndarray  # (n, 4) lon_min, lat_min, lon_max, lat_max
    source: str
    attribution: str = ""

    def lookup(self, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
        """District index per point (-1 if outside every polygon)."""
        lat = np.asarray(lat, float)
        lon = np.asarray(lon, float)
        out = np.full(lat.shape, -1, dtype=np.int32)
        for i, rings in enumerate(self.rings):
            b = self.bboxes[i]
            cand = (out < 0) & (lon >= b[0]) & (lon <= b[2]) & (lat >= b[1]) & (lat <= b[3])
            if not cand.any():
                continue
            idx = np.nonzero(cand)[0]
            inside = np.zeros(idx.size, dtype=bool)
            for ring in rings:
                inside ^= _in_ring(lon[idx], lat[idx], ring)
            out[idx[inside]] = i
        return out


def _in_ring(x: np.ndarray, y: np.ndarray, ring: np.ndarray) -> np.ndarray:
    xi, yi = ring[:, 0], ring[:, 1]
    xj, yj = np.roll(xi, 1), np.roll(yi, 1)
    cross = ((yi[None, :] > y[:, None]) != (yj[None, :] > y[:, None])) & (
        x[:, None]
        < (xj - xi)[None, :] * (y[:, None] - yi[None, :]) / np.where(yj - yi == 0, 1e-12, yj - yi)
        + xi[None, :]
    )
    return (cross.sum(1) % 2) == 1


def grid_geojson(rows: int = 3, cols: int = 4) -> dict:
    """A rows x cols grid of simulation zones over the simulator bbox."""
    bb = load_sim_config()["world"]["bbox"]
    lat0, lat1, lon0, lon1 = bb["lat_min"], bb["lat_max"], bb["lon_min"], bb["lon_max"]
    feats = []
    for r in range(rows):
        for c in range(cols):
            a0, a1 = lat0 + (lat1 - lat0) * r / rows, lat0 + (lat1 - lat0) * (r + 1) / rows
            o0, o1 = lon0 + (lon1 - lon0) * c / cols, lon0 + (lon1 - lon0) * (c + 1) / cols
            k = r * cols + c + 1
            feats.append(
                {
                    "type": "Feature",
                    "properties": {"name": f"SZ{k:02d}", "label": f"Simulation zone {k}"},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[[o0, a0], [o1, a0], [o1, a1], [o0, a1], [o0, a0]]],
                    },
                }
            )
    return {
        "type": "FeatureCollection",
        "properties": {
            "source": "simulation zones: a 4 x 3 grid over the simulator bbox, not real "
            "district boundaries"
        },
        "features": feats,
    }


@cache
def load() -> Districts:
    path = project_root() / "config" / "districts.geojson"
    gj = json.loads(path.read_text(encoding="utf-8"))
    names, labels, rings, boxes = [], [], [], []
    for f in gj["features"]:
        g = f["geometry"]
        polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        rs = [np.asarray(p[0], float) for p in polys]  # outer rings (holes ignored)
        allp = np.vstack(rs)
        names.append(f["properties"]["name"])
        labels.append(f["properties"].get("label", f["properties"]["name"]))
        rings.append(rs)
        boxes.append([allp[:, 0].min(), allp[:, 1].min(), allp[:, 0].max(), allp[:, 1].max()])
    return Districts(
        names,
        labels,
        rings,
        np.array(boxes),
        gj.get("properties", {}).get("source", str(path.name)),
        gj.get("properties", {}).get("attribution", ""),
    )


if __name__ == "__main__":
    out = project_root() / "config" / "districts.geojson"
    out.write_text(json.dumps(grid_geojson(), indent=1))
    print(f"wrote {out}")
