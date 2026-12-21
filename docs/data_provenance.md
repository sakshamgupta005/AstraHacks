# Data provenance: where each world input comes from

Status of each input in v2 (default) and World v3 (`world.version: v3`, opt-in; Session 10).
"Real public data" = an official or open source we downloaded or read; "user-supplied" =
a file the user gave us, not independently verified; "assumption" = labelled in
`config/sources.yaml` or `config/params.yaml`.

| input | v2 | v3 | source, access date | in git? |
|---|---|---|---|---|
| Road network | real public data | same | OpenStreetMap via osmnx, 2026-12-16 (ODbL) | yes (`config/cities/cache/delhi/roads.npz`) |
| City boundary | bbox (assumption) | real public data | OSM / Nominatim "Delhi, India", 2026-12-20 (ODbL) | yes (`.../v3/boundary.geojson`) |
| Station sites | synthetic grid on corridor traffic | user-supplied list | Battery Smart listings (Google Maps) from the user's teammate, 2026-12-20: 243 rows, 1 mislocated duplicate dropped by hand, 1 duplicate within 30 m, 36 outside Delhi (Gurugram etc.), 198 Battery Smart + 7 competitor kept. OSM cross-check: 26 OSM swap/brand points, 1 of 198 within 100 m (OSM barely maps these). | no: kept out of the repo at the user's request (Session 10 close); `scripts/build_v3.py` rebuilds the cleaned copy from the user's raw list, which must be placed in `data/external/stations/` |
| Chargers, packs per station | assumption (N_min logic) | same | ADR 024 / 025 | - |
| Cost of a partial pack to the driver (`PART_INR`, `scripts/s10_report.py`) | assumption: INR 10 / 20 / 40 (low / mid / high) per partial visit (Session 11, review U2) | same | no source found; to be added to the tornado chart | - |
| Cost of a failed visit (`FAIL_INR`, `scripts/s10_report.py`) | assumption: INR 30 / 60 / 120 (low / mid / high) per visit with no pack (Session 11, review U2) | same | no source found; to be added to the tornado chart | - |
| Rush-hour traffic | none (flat speed) | real public data | TomTom Traffic Index, New Delhi, weekday x 2 h travel time for 10 km, read 2026-12-20 | yes (`data/external/traffic/delhi_hourly_travel_time.csv`) |
| E-rickshaw speed cap | - | assumption (25 km/h) | no source found | - |
| Transit anchors | OSM metro, rail, bus terminals, markets | real public data (structure) | OSM route relations via Overpass, 2026-12-20: 730 bus/metro routes, 1,036 bus + 204 metro stops after merging platforms (ODbL). Official DMRC / DTC GTFS (delhi.transportstack.in, formerly otd.delhi.gov.in) needs a registration key: not downloaded. | yes (`.../v3/transit.json`); raw Overpass answer not committed: `scripts/build_v3.py` rebuilds it |
| Corridor popularity | Zipf over a random ranking (assumption) | routes serving each end stop x kind weight (structure real, weight assumption) | no station-level ridership found | - |
| Station demand | nearest corridor midpoint | corridors within 1 km, shared (assumption on reach) | - | - |
| Weather | real public data | same | Open-Meteo archive | yes |
| Swap rate check (not an input) | sim: 0.96 visits / 1.74 packs per driver-day | v3 fixed: 0.92 / 1.67 | Battery Smart, Aug 2024 (Autocar Professional, see docs/data-sources.md): about 2 swaps per driver per day; unit of a "swap" not stated | - |
| Station throughput check (not an input) | sim: 40 visits / 73 packs per station-day | v3 fixed: 39 / 70 | Battery Smart, Aug 2024: about 91 swaps per station per day, all-city average | - |
| Pack capacity | assumption 2.56 kWh (51.2 V x 50 Ah) | same | Battery Smart packs about 2 kWh (Autocar Professional, see docs/data-sources.md); default not changed this session | - |

## To switch to official GTFS
Register at https://delhi.transportstack.in/, download the DMRC and DTC static GTFS, unzip to
`data/external/transit/dmrc/` and `data/external/transit/dtc/` (`stops.txt`, `trips.txt`,
`stop_times.txt`), and rerun `uv run python scripts/build_v3.py delhi`. The build prefers
GTFS when present and labels the source in `transit.json`.

## Known issues in the station list
- Fixed (Session 10): two listings of the same shop (F-23/24 Dakshinpuri, 110062) sat
  1.3 km apart. Kept the one inside the locality (0.13 km from the 110062 centroid, 0.43 km
  from Dakshinpuri, OSM Nominatim); dropped the other (`DROP` in scripts/build_v3.py).
- 59 of the listed sites have another listed site within 300 m (none within 100 m after the 30 m
  de-duplication): dense clusters or listings for the same shop; not merged.
- The `district` column is the teammate's label (flag `DISTRICT_LABEL_REQUIRES_VALIDATION`
  on some rows); counts per district are reported as given.
