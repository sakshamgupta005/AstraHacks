# Data sources

What each geographic or external input is, where it came from, and its licence.

## Districts on the live map: OpenStreetMap (ODbL)

`config/districts.geojson` holds Delhi's 13 districts.
- **Source:** OpenStreetMap boundary relations with `boundary=administrative`,
  `admin_level=5`, inside the Delhi relation (`admin_level=4`). They were listed with the
  Overpass API (overpass-api.de) and each polygon was exported from
  polygons.openstreetmap.fr (relations 21181211–21181223), simplified to 0.0005°.
- **Downloaded:** 2026-12-15. Built with `scripts/build_districts.py`.
- **Licence:** Open Database License (ODbL) 1.0. **Attribution: "© OpenStreetMap
  contributors"**. It is shown on the map: every live frame carries `map_attribution`.
- **Coverage:** the simulator's bounding box reaches past Delhi into NCR. A final
  catch-all feature, "Outside Delhi (NCR)", takes every point no district contains (127 of
  296 simulated stations).
- **Fallback:** `python -m bg.geo.districts` writes the old 4 × 3 grid of "simulation
  zones" instead (not real boundaries).

## Station positions

Simulated (jittered grid, `bg.sim.stations.build_stations`). `config/stations.yaml` can
override any station with coordinates typed in by hand; every entry needs a `source`
(e.g. "noted manually from Battery Smart app map"). No scraping. The file ships empty.

## Field profiles

`profiles/*.yaml` for `make demo-replay`. Each field has `source: field-measured |
assumption`. `profiles/field_template.yaml` is all assumptions (simulator defaults).
