# World v3 (Session 10, built; before/after test not run yet)

Built behind `world.version` (default v2; per run `--world-version v3`). Nothing in v2
changed. The before/after test is registered in `docs/acceptance_log.md` and runs after
Session 10's stop point. Provenance: `docs/data_provenance.md`.

## Stations (Step 1)
- User-supplied list: 243 rows → 1 mislocated duplicate dropped by hand (same shop listed
  1.3 km apart; kept the point inside its locality), 1 duplicate within 30 m dropped, 36
  outside Delhi's OSM boundary dropped (mostly Gurugram) → 205 kept: 198 Battery Smart,
  7 competitors
  (competitors are kept in the cleaned file but never used as sites).
- Per district (as labelled in the list): West 52, North West 28, Central 27, New Delhi 22,
  South East 19, East 16, South West 13, Shahdara 12, North 8, South 5, North East 4.
- OSM cross-check: OSM has 26 battery-swap or Battery Smart points in the area; 1 of the
  198 listed sites is within 100 m of one. OSM barely maps these shops, so it cannot
  confirm the list; it is used as given and labelled "user-supplied, not verified".
- At N_min (44 stations) every site is real: 44 of 198 listed sites, picked greedily to
  cover the most corridor traffic within 1.5 km. Real 44, filled 0. Filling (at transit
  stops with the most uncovered traffic, never a grid) only happens above 198 stations.
- Known issue: 59 sites have another listed site within 300 m (not merged).

## Traffic (Step 2)
- TomTom New Delhi speed factor, weekday x 2 h, interpolated; divided by its 06:00-22:00
  mean so daytime km stay as calibrated. Applied to driver speed (km driven per hour) and
  to travel time to a station; e-rickshaws capped at 25 km/h (assumption).
- Factor vs day-average speed, Wednesday: 1.54 at 02:00, 1.11 at 08:00, 0.90 at noon, 0.74
  at 18:00, 1.22 at 22:00. Sunday 18:00: 0.96.
- Guardian may read the pattern (`world.traffic`, public), never a trip's true time. The
  nudge engine's ETA (`src/bg/learn/nudge.py`, Codex's folder) still uses a flat speed:
  request for whoever owns that file to multiply by `world.traffic.factor_utc(now, tz)`.

## Transit (Step 3)
- Official GTFS (DMRC, DTC) is behind a registration key on https://delhi.transportstack.in/
  (otd.delhi.gov.in redirects there). Not downloaded. To use it: unzip to
  `data/external/transit/dmrc/` and `data/external/transit/dtc/`, rerun
  `uv run python scripts/build_v3.py delhi` (GTFS is preferred when present).
- Used meanwhile: OpenStreetMap route relations (Overpass): 730 bus/metro routes, 1,036 bus
  stops and 204 metro stations after merging platforms within 80 m; median 3 routes a stop.
- Corridors start and end at real stops (the 480 stops with the highest weight start
  corridors; ends drawn among stops 3-5 km away by road, proportional to weight). End weight
  = routes serving the stop x kind weight (metro 3, bus 1; assumption). No station-level
  ridership was found, so route counts are the label.

## Demand (Step 4) — sanity table, seed 43, N_min
Each station's demand weight = traffic of corridors passing within 1 km (shared equally;
corridors with no station in reach go to the nearest), so the network total is unchanged.
Full table: `docs/reports/v3_sanity_seed43.md`. Busiest: 9.6 % of demand (row 14, New Delhi,
next to a 13-route bus stop) down to 2.9 % for the 10th; quietest 10 hold
1.1-1.2 % each, mostly next to 1-2-route metro stations in the north-west and west.
A 2-day smoke (seed 43, Guardian level 4) runs: 37 visits per station-day.

## Before/after (Step 5)
Not run (registered; after Session 10's stop point).

## Gurugram (city 2, behind v3, no runs)
- `config/cities/gurugram.yaml` (the existing v2 city file) gains a `v3:` block; inputs built
  with `uv run python scripts/build_v3.py gurugram`.
- Stations: the same user-supplied list inside Gurugram's OSM boundary: 34 kept, 31 Battery
  Smart + 3 competitors. OSM cross-check: 3 OSM swap points, 0 of 31 within 100 m.
- Transit: OSM route relations give only 35 stops (19 bus, 16 metro) from 161 routes
  crossing the area; with so few anchors one site takes 32 % of demand in a 31-station
  world (min 1.2 %). Official GTFS (DMRC covers Gurugram's metro) would help.
- Traffic: the New Delhi TomTom pattern is used as a proxy (ASSUMPTION; no Gurugram table).
- A 31-station v3 world builds (construction only). No runs this session.

## Gurugram demand fix (Session 11, construction only, no runs)
- Thin transit data (35 stops) let one site take 32 % of demand. Fix, behind Gurugram's
  city file only (Delhi unchanged): OSM demand anchors (markets, malls and retail land;
  offices and commercial land; industrial land; residential land), counted per ~0.5 km
  cell (455 residential, 221 office, 80 market, 66 industrial cells), weighted like one bus
  route per cell (residential half; ASSUMPTION), plus a cap: no site above 3x the average
  demand share (ASSUMPTION), excess shared out in proportion.
- New split (31 sites, seed 43, construction only): busiest site 9.7 % (the 3x cap binds),
  top three 24.5 %, median 2.1 %, smallest 1.4 %. Before (transit stops only): 32 % busiest
  (Session 10); 27 % with the same corridor count as now.
- Rebuild: `uv run python scripts/build_v3.py gurugram` (raw OSM answers cached under
  data/external/transit/). Gurugram stays off: nothing was run with it.
