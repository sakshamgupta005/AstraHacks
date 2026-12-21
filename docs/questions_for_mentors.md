# Questions for mentors / Battery Smart (one page)

The questions are ordered by how much each answer moves our wear-cut result. The swings
come from the Session 10 tornado chart: N_min world, level 4 full, seeds 43-45,
development, centre 35.3 % (`docs/reports/SESSION10_REPORT.md`, Part 1b). Each answer
replaces an assumption; the parameter is in brackets.

1. **How long do full packs sit at 90 %+ charge today?** After a pack reaches full, how long
   does it wait on the shelf, and do shops leave packs plugged in once they are full?
   (Swing 6.2 points.) If packs come off the charger as soon as they are full, today's shops
   already do part of what we do: our cut becomes about 29.4 %. If they sit plugged in for
   about 6 hours, it is about 35.6 %. [world: baseline plug-in behaviour]
2. **Chargers per station, against packs on the shelf.** How many chargers does a typical
   station have? We assume 0.35 chargers per stocked pack. (Swing 1.9 points.) At 0.25 our
   cut becomes 35.9 %; at 0.5 it becomes 34.0 %. This is also the biggest lever on baseline
   failures, so N_min and the guardrail are rerun once it is answered.
   [`stations.chargers_per_pack`]
3. **Confirm: about 2 swaps per driver per day, and what counts as one swap?** Battery
   Smart's Aug 2024 figures (100,000 daily swaps, 50,000+ drivers) give about 2. Is one swap
   one vehicle visit, or one pack (an e-rickshaw swaps two)? Our sim does 0.96 visits, or
   1.74 packs, per driver per day. (Swing 1.6 points for ±25 %.) At −25 % our cut becomes
   35.7 %; at +25 % it becomes 34.1 %. If a swap means a visit, our demand is about half the
   real one, so N_min would rise. (Proposed ADR 026.) [driver km per day, kWh per km]
3b. **Hourly swap profile at a typical station.** How are a typical station's swaps spread
   over the day (swaps per hour, or the busiest hour's share of the day)? We assume 86 % of
   drivers prefer 11:00-17:00, which makes a sharp midday peak. A flatter real profile
   would need fewer packs and chargers. (Not in the tornado; proposed ADR 026 tests it.)
4. **Swaps per station per day in Delhi.** The network average is about 91 per station per
   day (all cities). Our Delhi slice does 40 visits, or 73 packs. Is Delhi busier or quieter
   than average? (Not in the tornado.)
5. **Pack size and chemistry.** Public sources say about 2 kWh lithium-ion (Livguard among
   suppliers); we assume 2.56 kWh LFP. Is that right, for both 2W and 3W? A smaller pack
   means more swaps per km (see question 3). If the packs are NMC rather than LFP, our ageing
   model (Schimpe 2018, LFP/graphite) changes the size of the shelf-charge lever. (Not in
   the tornado.) [`battery.nominal_kwh`, `aging.*`]
6. **Charge time.** How long does a shop charger take to bring a returned pack (about 20 %)
   to full? We assume 0.5 C, about 1.7 h. (Not in the tornado; it sets how many chargers are
   needed.)
7. **Remote charger control.** Can chargers be started and stopped remotely, or does shop
   staff plug packs in by hand? This decides automatic vs advisory mode. (Shop compliance
   is not in the tornado.) [`scheduler.compliance`]
8. **Nudge response.** What would make a driver go to a different station: coins, wait
   time, or a guaranteed full pack? (Swing 0.4 points.) If drivers need twice our price,
   the cut becomes 35.7 %; if half, 35.3 %.
9. **Pack cost and life.** What does a pack cost, and when is it replaced? We assume
   ₹20,000, replacement at 80 % SoH, and a 3-4 year life. (No effect on the wear cut. At
   ₹15k the net value is ₹490k per month; at ₹30k it is ₹1,064k. Development; a 21-day run
   scaled to a month; this network slice only.) [`ledger.money.pack_cost_rupees`,
   `ledger.money.eol_soh_pct`]
10. **Fleet packs per vehicle, and stock between stations.** How many packs does the
    network own per vehicle on the road? Do you move packs between stations? The result
    depends on this (wear cut 5 % at 1.5 packs per carried pack, 35 % at 2.7;
    `docs/packs_and_sensitivity.md`), but our reference world is now sized at N_min
    instead (ADR 025). [`sim.world.drivers_per_battery`]
11. **Opening hours.** What are typical opening hours, and what share of stations is open
    24 hours? We assume 08:00-22:00 and 10 %. [`stations.open_hour_local`,
    `stations.share_24h`]
12. **Service today.** At a busy station, what share of drivers leave without a full pack,
    or wait more than 5 minutes? This checks our baseline.
