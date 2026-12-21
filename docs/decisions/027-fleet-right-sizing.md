# ADR 027: Fleet right-sizing (packs per driver) as a separate operating mode

Status: **proposed, registered** (Session 12, 2026-12-21). Runs only on world v4 **after**
the registered blind test, so the headline is not touched.

## Context
Guardian knows who will come where and can nudge them. A pool of rotating, "repaired"
(charged) parts demanded at many sites is the repairable-spares problem: METRIC
(Sherbrooke, 1966) sizes such pools for a target availability at least investment. Two
lessons carry over: **pooling** (nearby stations covering each other through redirects need
less total stock) and **pipeline** (Palm's theorem: the stock needed is set by demand during
the turnaround time; shorter, better-timed charging means fewer packs). A pack never bought
is a 100 % saving on that pack.

## Decision (what is measured, fixed before any result)
1. **N_min per policy**, same 1,852 drivers and 44 stations, v4, CRN, stock by demand:
   the smallest fleet that passes the registered service guardrail (driver-minutes margin
   plus the failed-visit cap) for (a) baseline, (b) Guardian charging only, (c) Guardian +
   nudges, (d) Guardian + the shop-group planner with redirects (Part 5). Search: the
   Session 11 N_min grid method, 21 d, on seeds registered in the acceptance log before the
   run. Report packs per driver per policy; the gap (a) - (b/c/d) is packs not bought.
2. **Trade-off, both sides:** fewer packs cycle more (more cycle wear) and sit full less
   (less calendar wear). Report wear per pack, fleet replacement per year, and total cost =
   packs bought + packs replaced + coins + driver minutes x INR 2, at low / mid / high pack
   price (2 kWh packs; price stays a labelled assumption in config/sources.yaml).
3. **Growth view:** from the same N_min curves, how many more drivers today's fleet serves
   under Guardian at the same service.
4. **Wording rule:** a separate claim from its own registered test. **Never added to the
   wear-cut number**: one fleet cannot be both smaller and holding back charge to the same
   extent. Presented as two operating modes Battery Smart can choose between (keep the
   fleet and cut wear, or shrink/grow the fleet at today's wear), plus one combined point on
   the curve, measured as its own arm.
5. **Relative only:** "Guardian needs X % fewer packs per driver than today's practice in
   our world", never an absolute pack count for Battery Smart's network. Mentor question:
   how many packs per driver Battery Smart holds today.

## Consequences
- Part A snapshots speed up the N_min search (bracket from snapshots, confirm with full
  runs); the registered verdict is always full runs from day 1.
- Blocked by: the v4 blind test; Part 5 for arm (d).
