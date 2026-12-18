# Next sessions: brief

Start from the Session 8 part 2 freeze (eee6cd9, operating point level 1, habits on).
The work is split in two sessions. **Session A** = steps 1-3, then stop and report; the
chosen level is reviewed before **Session B** (steps 4-6) starts.

# Session A

## Step 1. Measurement rules (before any Guardian result)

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

## Step 2. Model changes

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
7. **Weighted routing (ADR 021).** Redirects, bookings and standing slots choose the shop with
   the lowest TOTAL cost, not the shortest distance. Cost = travel minutes + expected queue
   minutes + trust penalty + shop strain (ready packs vs forecast demand) + extra wear caused
   + coin cost, with weights as documented assumptions. Report how often the chosen shop is
   not the nearest one.
8. **Shop fairness.** Report each shop's daily and weekly swap income vs baseline. Points must
   at least offset any income a shop loses by following the plan. Report the worst-off shop.
9. **Drivers learn like people (ADR 020, every policy).**
   - Station choice by experience-weighted attraction (EWA; Camerer and Ho 1999,
     Econometrica 67(4)): attractions update from experience, then logit choice. Parameters
     are assumptions within published ranges.
   - Life events use only two mechanisms: a day off and a plan delay. "Festival / sick /
     errand" are story-log labels only. End-of-day fatigue: shorter detour tolerance late in
     the day. All assumptions.

## Step 3. Frontier rerun

10. **Shop compliance axis.** Run the 15-level frontier at shop compliance = 100 % (shops
    follow the plan exactly) as the main case, and at the reactive compliance of ADR 017 as
    the second case.
11. **Pass 2 rerun** under the normal/stress rule: levels 1-8, nudges off / spot / full,
    seeds 43-52. Choose the strictest passing level for the full system. Always show the
    nudges-off column at the same level, so the nudges' own share is visible.
12. Report alongside the frontier: handoffs per day, broken reservations, shared vs per-shop
    reserve, coin cost per driver by week, shop income fairness (worst-off shop).
13. **Per shop per month, income vs baseline.** List shops losing more than 10 %, for how
    many months, and whether they are structurally weak (low demand, isolated). Report the
    network revenue change alongside. (14-day runs cover part of one month; the full monthly
    view comes from the year world in step 5.)

**Stop here, report, and wait for review of the chosen level.**

# Session B

## Step 4. Part B acceptance (blind test) and projection

14. Wire B6 (fraud radar, `src/bg/learn/fraud.py`: plant fraud, export records, score
    precision/recall) and B7 (stock moves, `src/bg/learn/stock_moves.py`, cost per move) into
    the sim. Run B5-B7 at the chosen level on fresh seeds 11042-15042, with the normal/stress
    split.
15. **Physics-based projection, not a percentage.** For each pack, take its simulated daily
    state-of-charge and temperature profile (from the year-long world once it exists, else the
    14-day runs), integrate the Schimpe 2018 ageing model over 2 years with Delhi seasonal
    temperatures, and report packs reaching 80 % health and replacement cost (low/mid/high),
    baseline vs Guardian.

## Step 5. One world, one timeline (ADR 022)

16. The full-year run IS the demo world's history: 5k packs, 7 Feb 2026 to 5 Feb 2027,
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
    - Monthly learning curves (forecast error, nudge acceptance, coin cost per driver) and
      monthly wear, partial swaps, stranding and shop income.

## Step 6. Test only

17. **Graph demand model.** A spatio-temporal graph model of station demand (stations as
    nodes, road distance as edges). Adopt it ONLY if it beats the current LightGBM forecast
    on 8 of 10 tuning seeds; otherwise report it and keep LightGBM.
