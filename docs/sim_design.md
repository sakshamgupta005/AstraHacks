# Simulation v2 design (world and agents)

Code: `src/bg/sim/v2/` (hidden truth). Sources and assumptions: `config/sources.yaml`.
Decision record: `docs/decisions/009-simulation-v2-rule-bots.md`.

## City (configuration only)
`config/cities/<name>.yaml` (Delhi main, Gurugram second). Adding a city = adding a file and
running `scripts/build_city.py <name>` once (OSM, ODbL; cached in `config/cities/cache/`).
- Roads: simplified drivable graph (km per edge).
- Anchors: metro/rail stations, bus terminals, markets (OSM tags), weighted by kind.
- Corridors: shortest road paths from each anchor to 4 random road nodes 3-5 km away.
  Popularity = kind weight × Zipf(0.7) over a random rank: a few busy, many quiet.
- Stations: synthetic grid, the finest square grid with at least n cells holding corridor
  traffic; the n busiest cells get a station, snapped to the road graph. Manual positions in
  `<city>_stations_manual.yaml` override (source "noted manually from app map").
- Hours: 08:00-22:00, 10 % open 24 h (assumption), per-station overrides in the city file.
- Weather: hourly CSV (Open-Meteo, 2026 standing in for 2027). Demo window early Feb 2027;
  May window in the city file.

## Driver bots (structure of arrays)
Segments: e-rickshaw 85 % (2 packs/swap), delivery 2W 10 %, ride-hailing 2W 5 % (1 pack).
Personality = one option per trait category (10-20 weighted options each):
shift start, shift length, break length, swap threshold (40 → 5 %), value-of-time multiplier
(around INR 2/min), load factor; plus continuous draws: daily km (e-rickshaw triangular
37-58-123, delivery 90-100, ride-hailing ~80), rigidity (lognormal, hidden), 86 % prefer the
11-17 window, 15 % chase the plan minimum, 100-200 m daily detour.
- Corridor: main + 2 backups (nearby, popularity-weighted); 10 %/day on a backup.
- Home: a residential area 1.5-6 km from the main corridor, weighted to smaller areas
  (proxy for lower-cost housing; assumption). Commute legs open and close the shift and use
  charge (the km count includes them).
- Breaks are moved out of the passenger peaks (08:30-10:30, 17:30-20:00).
- Subscription: 26 swaps/month, 4 days off (single review; assumption). Chasers raise their
  threshold by 15 points when behind the pace.

## Choices (logit, rupees)
- Swap now vs later (every 15 min within 20 points of threshold):
  `U = 4·(threshold − charge) − travel_min·VOT + 25·[prefers window ∧ 11-17]
  − 60·[peak ∧ driving] + 20·[behind plan]`, `P(now) = 1 / (1 + exp(−U/10))`.
- Which station (4 nearest open): `U_s = −travel_min_s·VOT + 30·trust_ds + 10·Gumbel`;
  a failed visit tries the next best once, then the driver is "stranded at station".
- Partial-pack offer (2W): `U = coins·1 − rigidity·VOT·10·missing_share`, logit.
- Safety: charge ≤ energy to the nearest open station + 3 points → swap now. A pack hitting
  0 % while driving = "ran out on the road" (90 min tow, then the nearest open station).
- Travel: straight line × 1.3 circuity at 15 km/h (e-rickshaw) / 22 km/h (2W); travel energy
  comes off the pack before the swap.

## Memory, trust, word of mouth
Trust per driver per station starts at 0.7. A bad visit (no useful pack, a pack below 60 %,
a closed station) drops it by 0.35; a good visit adds 0.03 (slow). Below the prior it
recovers with a 10-day half-life. Drivers on the same main corridor take 20 % of a bad
experience.

## Shops
Per station: daily open/close jitter, 30 % take a 30-60 min lunch break (13:00-15:30), 2 %
closed days (unannounced), plug-in delay (exponential, mean 8 min), plan compliance 85-100 %
(fraud shops 50 %), stock level ×0.5-1.6, 2 % planted fraud shops (answer key only). Shops
report "no stock" hourly, only for their own station. Economics: INR 55/swap partner share,
~25 pairs, ~12 h/day, ~40 swaps/day (evreporter); electricity INR 9/kWh (assumption).

## Events
`events.Event(kind, start, end, planned, station | lat/lon+radius, magnitude)`: shop closure,
power cut, road blockage, road jam, demand surge. `events.affected(world, ev)` returns the
station(s)/road, the 3 nearest alternatives and the drivers whose registered station or
corridors are hit. Closures reuse the v1 closure path (planned = announced to Guardian).

## Story log
Every bot decision with its reason (`swap: below threshold`, `bad_experience: no full pack`,
`parked_for_night`, ...) goes to an append-only Parquet file per run. API:
`/v1/sim/bots/{id}/story?day=` (tag `sim_only`; Guardian never calls it).

## Hidden-truth wall
Guardian sees the world through `guard.WorldView` (swap records, telemetry, offers, shop
reports, registered station). Hidden: personalities, trust, shop traits, fraud key, story,
ageing truth. `tests/test_hidden_truth.py`: static imports and attribute reads, a
subprocess import check, and the runtime guard.

## Swap timing vs the 11:00-17:00 survey (Session 7)
The Delhi survey's 86 % measured when drivers *prefer to charge their own batteries*, not
when they swap. The model keeps only a mild, assumed preference (INR 25 bonus for 86 % of
drivers) and does not force swaps into the window. Simulated: 56 % of visits fall in
11:00-17:00 (seed 42); there is no swap-timing source to compare against.

## Opening hours and lunch breaks (Session 7, ADR 010)
Drivers plan with posted hours and regular lunch breaks; early starters top up in the
evening. Only surprise closures and closed days are found on arrival.
