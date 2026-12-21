# ADR 026 (PROPOSED for Session 12): calibrate the swap rate and pack size to Battery Smart's published figures

Status: proposed, not applied. No default changes in Session 11.

## Context
Battery Smart reported (Aug 2024) about 100,000 daily swaps by 50,000+ drivers at 1,100
stations: about 2 swaps per driver per day and 91 per station per day, network averages
across 30+ cities (docs/data-sources.md). Packs are about 2 kWh.

The simulator, from existing baseline runs (seeds 43-52, 21 d; fixed v3 seeds 43-44, 7 d):

| world | packs per driver-day | visits per driver-day | visits per station-day | packs per station-day |
|---|---|---|---|---|
| v2 N_min (8,000 packs) | 1.74 | 0.96 | 40 | 73 |
| v2 1.25x (10,000) | 1.74 | 0.96 | 40 | 73 |
| v3 fixed, 8,000 | 1.67 | 0.92 | 39 | 70 |
| v3 fixed, 10,000 | 1.67 | 0.92 | 39 | 70 |

In the sim, one swap visit = one driver visit; an e-rickshaw visit moves a pair (81 % of
visits are pairs), so packs per visit is about 1.8. Pack capacity is 2.56 kWh (assumption).

## Reading
- If a published swap is a **pack**, the sim (1.74) is 13 % below 2; if it is a **vehicle
  visit**, the sim (0.96) is about half. Either way the sim's rate is not above the
  published one, so it does not explain why the 2.7-packs-per-driver world failed by too
  much demand. Matching 2 visits per driver-day would roughly double demand and make N_min
  harder, not easier. Part 1b found the swap rate to be a top lever, so this is still the
  first input to settle.
- A 2.0 kWh pack instead of 2.56 kWh means more swaps per km for the same driving, which
  also pushes demand up.
- Per station: the sim's Delhi slice has 40 visits / 73 packs per station-day vs a 91
  swaps all-city average. Delhi may be busier or quieter than the average; do not
  calibrate to it blindly.

## Proposal
Once mentors confirm the unit of a swap (mentor question pack), set the drivers' daily
energy use (km per day, kWh per km) and the pack capacity so the sim's swaps per driver per
day match about 2 in that unit.

## Test it needs (registered before the run)
- Before/after on the same seeds (43-52, CRN on, 21 d): baseline N_min recheck (fail
  <= 1 % network, <= 3 % at stations with >= 100 visits, every seed) and the swap rate.
  Pass for the calibration: swaps per driver-day within +/- 10 % of 2 in the confirmed unit.
- Then a new N_min, and the frontier and driver-minutes guardrail re-run at it, as a new
  registered test. All numbers from the old rate are marked superseded if N_min moves.

## Second test: time-of-day demand profile (Session 12, user request 2026-12-21)
The sim concentrates swaps in a midday window: 86 % of drivers (`swaps.preferred_window_share`,
an assumption; the Delhi survey behind it measured when drivers charge their own batteries,
not swap timing) get a utility bonus (`choice.window_bonus_rupees`) for swapping between
11:00 and 17:00 (`swaps.preferred_window_start_h` / `_end_h`), and working drivers get a
peak-stop penalty. A sharp peak needs more packs and chargers at the busy hours, so peak
sharpness, rather than the daily swap rate, may be why the 2.7-packs-per-driver world
(5,000 packs) fails.

Test (registered before the run; baseline only, no Guardian):
- World: v2 Delhi, 5,000 packs, 1,852 drivers, 44 stations, stock by demand, 21 d, CRN on,
  seeds 43-52.
- Arms: (a) current profile; (b) flatter profile: preferred-window share 0.86 -> 0.43 and
  the window bonus halved; (c) flat: share 0 (no window preference). Same daily swap rate
  in every arm (checked: swaps per driver-day within +/- 3 % of arm a).
- Report per arm: swaps per driver-day, peak-hour share of swaps (busiest hour / daily),
  failed visits (network and worst station with >= 100 visits), and whether the N_min
  recheck criterion (<= 1 % network, <= 3 % per station, every seed) passes at 5,000.
- Reading: if (b) or (c) passes, or cuts failures by more than the "swaps per driver -25 %"
  row of the Session 10 sensitivity table (SESSION10_REPORT, Part 1b), peak sharpness
  is the lever; if failures barely move, it is not. No default changes from this test
  alone: the real hourly profile comes from mentors (question pack).
