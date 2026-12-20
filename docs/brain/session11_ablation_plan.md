# Session 11: pre-registered on/off test of the brain rules (written in Session 10, NOT run)

Every rule in `docs/brain/rules_catalogue.md` that was built stays **Proposed** until it
passes this test. Rules and pass criteria are fixed here, before any result.

## Design
- Seeds: tuning 43-52 only (all ten; seed 45 "surge station" and seed 48 stress world
  included, also reported without each).
- Worlds: N_min (8,000 packs) and 1.25 x N_min (10,000), 1,852 drivers, 44 stations, stock
  by demand, 21 days, 100 % shop compliance (reactive compliance as a second report).
- Arms per seed and world: baseline; Guardian (the configuration that passed Session 10's
  guardrail, "G"); G + one rule (flags in `src/bg/brain/pipeline.py`).
- Rules tested one at a time: `shield` (with b2 on and off), `b2_conformal` (with shield),
  `b3_newsvendor` (with shield + b2), `b1_fallback`, `b5_cold`, `b6_heat` (also on a
  May start, the only cached hot weather), `b8_surprise`. `b11_tariff` is a hook with a flat
  tariff and is not tested (no effect by construction).
- Metrics: terminal-corrected wear (scripts/part1_report.py), failed visits, partial packs
  per 1,000 pair visits, stranded, P90 wait at peak, reason-code counts.

## B3 cost sweep (fixed now)
B3's floor depends on two money assumptions, so it is tested over a grid, not one value:
stockout cost ₹20 / ₹60 / ₹150 (isolated station), each with and without the
nearby-alternative discount (with: an open station within 2 km holding at least 3 full packs
cuts that cost to a third, `Costs.alt_discount`; without: `--no-alt`). Six arms, each
G + shield + b2 + b3, same seeds and worlds as above.
Report for each arm:
- where q* lands: median, P10 and P90 across open station-steps (`brain.json` `q_star`);
- how often the 0.995 cap binds (`cap_share`, `cap_binds`; the cap is kept and every bind
  is counted);
- share of station-steps with a nearby alternative (`alt_share`);
- wear and service against G, with the keep rule below.
If q* sits at or near the cap in most arms, that is the result: losing a driver costs far
more than an hour of ageing, so a rush-hour stock cut never pays, and the saving has to come
from off-peak hours. No arm is chosen as "the" B3 setting from this sweep; it shows how much
the rule depends on the assumption.

## Changes after Session 10's smokes (development verdicts, set before Session 11)
- B5 and B8 are dropped: not tested.
- B1: before its on/off test, retune its trigger on seeds 43-52 only, under a cap: it may
  fire on at most 2 % of station-hours; the retuned trigger is logged before the test.
- B3 is tested inside level 4R (its registered protection floor) instead of on top of G.

## Keep rule (fixed now)
A rule is kept only if, on all ten seeds at BOTH worlds:
1. wear: mean paired difference (G + rule − G) in terminal-corrected wear < 0 (wear improves),
   and
2. service: it passes Session 10's guardrail **against G** (not against baseline):
   failed visits mean paired difference ≤ 0 or upper 95 % bound ≤ +0.05 percentage points,
   AND partial packs per 1,000 mean paired difference ≤ 0 or upper 95 % bound ≤ +0.5.

Exception, set now: `shield`, `b1_fallback` and `b8_surprise` are safety rules. They are
kept if they pass the service test against G with service **strictly better** on mean
failed visits, even if wear rises by less than 0.5 points; the wear cost is reported.

Rules that fail are marked "tested, dropped" in the catalogue with the numbers. Kept rules
are then tested together (all kept flags on vs G, same test), because rules can interfere;
if the combination fails, drop the rule with the smallest single-rule wear gain and retest
(at most two rounds, each logged).

## Logging
Every arm is an attempt in `docs/acceptance_log.md` (pass or fail), registered there before
the runs with this plan's commit hash.
