# ADR 009: Simulation v2 with rule-based driver and shop bots

Status: accepted (Session 6, 16 Dec 2026)

## Context
v1 drivers were a random walk around a home station, all with one pack. The planner was
tuned and judged on that world. A judge (or a pilot) will ask how it behaves with real
patterns: corridors, homes, pairs of packs on e-rickshaws, trust lost after a bad visit,
shops that close for lunch.

## Decision
- A v2 world (`bg.sim.v2.world.WorldV2`) subclasses the v1 world. It keeps battery physics,
  ageing truth, inventories, policies and telemetry, and replaces the city, drivers, shops
  and weather. v1 stays for comparison.
- Bots are plain Python rules with seeded RNGs. No AI, no LLM, no API keys.
- Decisions are logit (random utility): utility in rupees, Gumbel noise (scale INR 10).
  - swap now vs later: `U = k_safety·(threshold − charge) − travel_min·VOT
    + window bonus − peak penalty + plan-minimum bonus`, P(now) = 1/(1+e^(−U/scale)),
    re-evaluated every 15 min once charge is within 20 points of the threshold;
  - station: `U_s = −travel_min_s·VOT + 30·trust[d,s] + Gumbel` over the 4 nearest open;
  - partial-pack offer: `U = coins − rigidity·VOT·10 min·(missing charge share)` (hidden
    rigidity; everyone has a price).
  - Safety overrides: below the charge needed to reach the nearest open station (+3 points)
    the driver swaps now; "ran out on the road" is counted apart from "stranded at station".
- Hidden-truth wall: everything in `bg.sim.v2` is hidden; policies receive a `WorldView`
  that raises on hidden attributes; a static test checks imports and attribute reads.
- Pairs: an e-rickshaw swap moves 2 packs, written as 2 swap records (`policy.on_swap` per
  pack). To keep station stock comparable to v1, v2 has fewer drivers per pack:
  `drivers_per_battery / (1 + e-rickshaw share)`, so the same ~37 % of packs sit in vehicles.

## Consequences
- The planner now sees demand from corridors (busy and quiet stations), pairs, and drivers
  who move away from a station after a bad visit. Results are not comparable number-for-
  number with v1: see docs/progress.md (Session 6) for the v1 → v2 comparison.
- Most behaviour numbers are assumptions (see sources.yaml counts); they are labelled.
