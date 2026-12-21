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

## Simulation v2 cities: OpenStreetMap roads, anchors, residential areas (ODbL)

- **What:** drivable road graph (trunk/primary/secondary/tertiary/unclassified, simplified,
  largest connected component), anchors (metro and rail stations, bus terminals, markets
  and malls from OSM tags) and residential land-use areas for Delhi and Gurugram.
- **How:** `scripts/build_city.py <city>` with osmnx 2.2 (Overpass API + Nominatim), run
  once on **2026-12-16**; cached in `config/cities/cache/<city>/` (roads.npz, anchors.json,
  residential.npy, meta.json with counts and the download date) so the simulator runs offline.
- **Licence:** ODbL 1.0, "© OpenStreetMap contributors". Derived data stays under ODbL.

## Simulation v2 weather: Open-Meteo historical API (CC BY 4.0)

- Hourly 2 m temperature for Delhi (28.61, 77.21) and Gurugram (28.46, 77.03), 15 Jan to
  15 Jun **2026**, downloaded 2026-12-16 from `archive-api.open-meteo.com` (no key) into
  `config/weather/<city>.csv`. 2027 dates (the February demo window, the May window) use the
  same month-day and hour of 2026: an assumption, since 2027 has not happened yet.

## Simulation v2 behaviour sources

Every behavioural parameter is in `config/sources.yaml` with value, unit, source URL or
`assumption: true`, and a one-line note. Station positions stay synthetic unless entered by
hand in `config/cities/<city>_stations_manual.yaml` (source "noted manually from app map");
nothing is scraped.

## Battery Smart published network figures (calibration check, Session 11)

Supplied by the user on 2026-12-21; the links have not been re-opened by Claude. Used for
a calibration comparison only: no simulator default is set from them.
- Aug 2024: 1 lakh (100,000) daily swaps, 50,000+ drivers, 1,100 stations in 30+ cities
  ([Autocar Professional](https://www.autocarpro.in/news/battery-smart-achieves-1-lakh-daily-swaps-on-its-ev-battery-swapping-network-121925)).
  Network averages: about 2 swaps per driver per day, about 91 swaps per station per day.
- Later: 1,600+ stations, 50+ cities, 90,000+ active users, 95 M+ cumulative swaps
  ([Inc42](https://inc42.com/features/inside-battery-smarts-playbook-for-building-battery-swapping-network-across-50-cities/)).
- Packs about 2 kWh lithium-ion, suppliers such as Livguard
  ([Autocar Professional](https://www.autocarpro.in/news-national/battery-smart-to-expand-to-25-cities-across-india-by-end-fy2023-113512)).
- What one published "swap" counts (a vehicle visit, or a pack) is not stated.
