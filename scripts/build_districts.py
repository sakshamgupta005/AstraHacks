"""Build config/districts.geojson from OpenStreetMap district relations (ODbL).

    python scripts/build_districts.py <dir with rels.json and r<relation_id>.json files>

Inputs (downloaded 2026-12-15, see docs/data-sources.md):
- rels.json: Overpass API answer, admin_level=5 relations inside Delhi (admin_level=4);
- r<id>.json: polygons.openstreetmap.fr GeoJSON per relation, simplified (0.0005 deg).
The simulator's bbox reaches past Delhi into NCR, so a last catch-all feature "Outside
Delhi (NCR)" covers the bbox; lookup assigns it only to points no district contains.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bg.common.config import load_sim_config, project_root  # noqa: E402

SOURCE = (
    "OpenStreetMap district boundaries (admin_level=5 in Delhi), via Overpass API and "
    "polygons.openstreetmap.fr, simplified 0.0005 deg; downloaded 2026-12-15"
)


def rnd(c):
    return [rnd(x) for x in c] if isinstance(c[0], list) else [round(c[0], 5), round(c[1], 5)]


def main(d: Path) -> None:
    rels = json.loads((d / "rels.json").read_text(encoding="utf-8"))["elements"]
    feats = []
    for e in sorted(rels, key=lambda e: e["tags"].get("name:en") or e["tags"]["name"]):
        name = e["tags"].get("name:en") or e["tags"]["name"]
        g = json.loads((d / f"r{e['id']}.json").read_text(encoding="utf-8"))
        feats.append(
            {
                "type": "Feature",
                "properties": {"name": name, "label": name, "osm_relation": e["id"]},
                "geometry": {"type": g["type"], "coordinates": rnd(g["coordinates"])},
            }
        )
    bb = load_sim_config()["world"]["bbox"]
    o0, o1, a0, a1 = bb["lon_min"], bb["lon_max"], bb["lat_min"], bb["lat_max"]
    feats.append(
        {
            "type": "Feature",
            "properties": {"name": "Outside Delhi (NCR)", "label": "Outside Delhi (NCR)"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[o0, a0], [o1, a0], [o1, a1], [o0, a1], [o0, a0]]],
            },
        }
    )
    gj = {
        "type": "FeatureCollection",
        "properties": {
            "source": SOURCE,
            "licence": "ODbL 1.0",
            "attribution": "© OpenStreetMap contributors",
        },
        "features": feats,
    }
    out = project_root() / "config" / "districts.geojson"
    out.write_text(json.dumps(gj, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out}: {len(feats)} features, {out.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
