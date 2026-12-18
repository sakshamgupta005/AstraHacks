# Next session (Session 9): brief

Start from the Session 8 part 2 freeze (eee6cd9, operating point level 1, habits on).
Items are listed in run order; numbers in brackets are the planned ADRs.

## A. Measurement rules first (before B5-B7)

1. **Ceiling consistency.** Measure the oracle ceiling and Guardian's wear cut the same way:
   (a) whole run, (b) steady state, excluding the first 14 days (warm-up). Guardian must never
   beat the oracle; if it does, find the bug. Report both, with share of ceiling for each.
   Steady state is the demo-relevant number (the demo world arrives trained on a year).
2. **Normal vs stress worlds (ADR 023).** Fix the rule BEFORE looking at Guardian results:
   classify each seed by baseline stranding per 1,000 driver-days (and stations below 0.5 days
   of stock). Set the threshold from the baseline distribution over seeds 43-52 and write it
   into the acceptance log first. Acceptance is judged on normal worlds; in stress worlds
   Guardian must not exceed baseline stranding by more than 10 %. Always report both groups.
3. **Queue calibration.** Report the handover time and staff per station used. Use a sourced
   handover time if one exists (else ~2-3 min, assumption); 1-2 staff per station. Re-check
   P90 waits at peak: a P90 of 0 min at rush hour is not credible.

## B. Model changes (before the frontier rerun)

4. **Late-reservation handoff (ADR 018).**
   - Detect that a driver with a reserved pair (booked or standing slot) will be late: GPS
     heading away, a long trip in progress, slow drain, or a "running late" tap / voice.
     Update his expected arrival (P10/P50).
   - Release his pair to another driver ONLY IF a replacement pair can be full before his new
     earliest arrival (P10), given the chargers free at that shop; start charging it at once.
   - Count broken reservations (he arrives, nothing ready). Target zero. Report handoffs per
     day and broken reservations.
5. **Shared reserve across nearby shops.** Compute cover for clusters of shops within
   ~1.5 km together, not shop by shop; steer extra drivers to whichever shop holds the shared
   spare. Report total full packs held and wear, shared vs per-shop cover.
6. **Incentives (ADR 019).**
   - Shop points stay small and are paid only for following the charging plan. The main
     zero-cost reward is a priority pair held at rush hour.
   - Driver coins taper as habits form; report coin cost per driver by week.
   - Flag stations charging more than 2x forecast need for a "field team call" (dashboard
     item, no money).
   - No per-redirect notice to shops. The only shop instruction: "give this pack to the next
     customer; your regular is covered".
7. **Shop fairness.** Report each shop's daily and weekly swap income vs baseline. Points must
   at least offset any income a shop loses by following the plan. Report the worst-off shop.
8. **Drivers learn like people (ADR 020, every policy).**
   - Station choice by experience-weighted attraction (EWA; Camerer and Ho 1999,
     Econometrica 67(4)): attractions update from experience, then logit choice. Parameters
     are assumptions within published ranges.
   - Life events: sick days, festival days, family errands, end-of-day fatigue (shorter
     detour tolerance late in the day). All assumptions.

## C. Frontier rerun

9. **Shop compliance axis.** Run the 15-level frontier at shop compliance = 100 % (shops
   follow the plan exactly) as the main case, and at the reactive compliance of ADR 017 as
   the second case.
10. **Pass 2 rerun** under the normal/stress rule: levels 1-8, nudges off / spot / full,
    seeds 43-52. Choose the strictest passing level for the full system. Always show the
    nudges-off column at the same level, so the nudges' own share is visible.
11. Report alongside the frontier: handoffs per day, broken reservations, shared vs per-shop
    reserve, shop income fairness (worst-off shop), coin cost per driver by week.

## D. Part B acceptance

12. Wire B6 (fraud radar, `src/bg/learn/fraud.py`: plant fraud, export records, score
    precision/recall) and B7 (stock moves, `src/bg/learn/stock_moves.py`, cost per move) into
    the sim. Run B5-B7 at the chosen level on fresh seeds 11042-15042, with the normal/stress
    split. Then the two-year projection (`scripts/projection.py`) with share of ceiling.

## E. One world, one timeline (ADR 022)

13. The full-year run IS the demo world's history: 5k packs, 7 Feb 2026 to 5 Feb 2027,
    recorded Open-Meteo weather for those dates. The demo's 14-day warm-up = the last 14 days
    of this run; live day 15 = 6 Feb 2027. No separate 14-day warm-up world.
    - Guardian's models (forecasts, price beliefs, habit and standing-slot state, shop
      scores) are trained on the year and carried into day 15 as they stood at its end.
    - The live engine and "because" links reference only the last 14 days (performance).
    - Habit tags per driver and per shop from the whole year, stored in the bot profile, e.g.
      usual shop and time with a count ("Shop X ~07:00, 212 of 240 working days"), lateness
      rate, offer acceptance and preferred reward type, standing-slot history, trust per
      shop. Mark each tag "observable by Guardian" (swaps/telemetry/offers) or "sim-only
      truth"; the wall test must cover this.
    - The run must still pass the long-world explanation first (40-46 % steady state vs the
      31 % from 7-day runs; see docs/progress.md, Session 8 part 2).

## F. Test only

14. **Graph demand model.** A spatio-temporal graph model of station demand (stations as
    nodes, road distance as edges). Adopt it ONLY if it beats the current LightGBM forecast
    on 8 of 10 tuning seeds; otherwise report it and keep LightGBM.
