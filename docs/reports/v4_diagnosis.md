# v4 diagnosis: stuck small stations and the 2.7-packs collapse

Session 11 note 6. All runs here are **diagnostic** (baseline, v4, CRN, 7 days, seeds 43
and 44, registered in `docs/acceptance_log.md` before running). Data:
`data/sim_v2/s11/diag`; harness and report: `scripts/diag_v4.py`. Nothing was tuned and
no fix is applied yet. The headline waits for the fixed v4.

Definitions used here: an **attempt** is a swap or a stranding (no useful pack at the one
or two shops the driver tried). A **retry** is an attempt within 3 h after the same driver
was stranded. The **failure rate** here is stranded first attempts / first attempts
(partials are left out; the probe's rate counts every attempt, retries included).

## Step 1: throughput budget

True demand comes from the 16,000-pack worlds, where hardly anyone is stranded:
**about 6,340 packs a day** (seed 43: 6,329, seed 44: 6,355). At 5,000 packs, demand
cannot be read off the run itself: stranded drivers come back again and again, and
retries make up 61-64 % of all attempts.

| | 5,000 packs (0.35 chargers/pack) | 5,000 packs, 1.0 chargers/pack | 16,000 packs (0.35) |
|---|---|---|---|
| packs needed / day (demand) | ~6,340 | ~6,340 | 6,329 / 6,355 |
| shelf packs (rest on vehicles) | 1,596 / 1,551 | 1,596 / 1,551 | 12,596 / 12,551 |
| shelf turnover needed / day | **4.0** | **4.0** | 0.5 |
| chargers | 557 / 543 | 1,596 / 1,551 | 4,411 / 4,392 |
| average charge time (healthy mix, from 16,000) | 1.37-1.39 h | 1.37-1.39 h | 1.37-1.39 h |
| charges possible / day, staff plug only while open (about 14 h) | ~5,500 / ~5,200 | ~16,000 | ~49,000 |
| ... plus the one session each charger finishes after closing | ~6,050 / ~5,750 | ~17,600 | ~53,000 |
| ... if packs could be plugged 24 h | ~9,700 / ~9,500 | ~27,900 | ~77,000 |
| chargers busy while open (measured) | 88 % | 38-44 % | 17-18 % |
| stranded first attempts (measured) | 58.0 % / 60.8 % | 12.6 % / 20.9 % | 0.84 % / 0.55 % |

Charges possible = chargers x hours a pack can be plugged in / average charge time.
Staff plug packs only while the shop is open, about 14 h a day (08:00-22:00 with 20 min
jitter, lunch closures at 30 % of shops). A session that is running at closing finishes
overnight, but nothing new is plugged in until the shop opens.

**Which constraint binds:**
- **5,000 packs at 0.35 chargers/pack: chargers.** The charges possible (about 5,750-6,050 a
  day, overnight included) fall short of the 6,340 packs needed. Once drivers start
  getting stranded, they come back with emptier packs (1.9 h average charge instead of
  1.4 h), which cuts capacity further: a death spiral.
- **5,000 packs at 1.0 chargers/pack: packs on the shelf.** Chargers are idle 56-62 % of
  open hours. But every shelf pack must turn over 4 times a day inside a 14 h day. At the
  worst stations fewer than 2 packs are ready in 56-60 % of open hours.
- **16,000 packs: neither.** Turnover is 0.5 a day and chargers are 17 % busy. The worst
  stations fail for a different reason (H5).

Five worst stations, seed 43, measured in the runs. Packs needed are first attempts x packs
per visit. At 5,000 packs they are inflated by drivers who come back after more than 3 h,
so treat them as an upper bound.

| packs | st | first attempts / day | stranded (first) | 95 % CI | packs needed / day | chargers | open h / day | charges possible / day (open / + overnight) | shelf packs | turnover / day | chargers busy (open) | < 2 ready while open |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5,000 | 11 | 2,187 | 68.9 % | 68.1-69.6 % | 3,911 | 49 | 24.0 | 628 / 628 | 139 | 28.1 | 90 % | 67 % |
| 5,000 | 25 | 285 | 68.8 % | 66.8-70.8 % | 487 | 11 | 11.6 | 68 / 79 | 31 | 15.7 | 100 % | 100 % |
| 5,000 | 6 | 860 | 66.8 % | 65.6-68.0 % | 1,517 | 28 | 11.9 | 178 / 206 | 80 | 19.0 | 98 % | 100 % |
| 5,000 | 9 | 274 | 65.3 % | 63.2-67.4 % | 451 | 8 | 13.9 | 59 / 67 | 24 | 18.8 | 100 % | 99 % |
| 5,000 | 8 | 1,310 | 63.4 % | 62.5-64.4 % | 2,275 | 33 | 13.9 | 245 / 278 | 95 | 23.9 | 99 % | 100 % |
| 16,000 | 4 | 57 | 4.5 % (18) | 2.9-7.0 % | 109 | 95 | 12.5 | 865 / 960 | 271 | 0.4 | 15 % | 0 % |
| 16,000 | 36 | 52 | 2.2 % (8) | 1.1-4.3 % | 96 | 64 | 12.9 | 603 / 667 | 184 | 0.5 | 18 % | 0 % |
| 16,000 | 27 | 69 | 2.1 % (10) | 1.1-3.8 % | 115 | 55 | 13.5 | 541 / 596 | 156 | 0.7 | 24 % | 1 % |
| 16,000 | 0 | 280 | 1.8 % (35) | 1.3-2.5 % | 502 | 296 | 13.9 | 3,001 / 3,297 | 846 | 0.6 | 19 % | 0 % |
| 16,000 | 6 | 186 | 1.6 % (21) | 1.1-2.4 % | 334 | 181 | 11.9 | 1,573 / 1,754 | 516 | 0.6 | 25 % | 1 % |

## Step 2: hypotheses

| | Evidence | Verdict | Proposed fix | Effect on 5,000-pack failure | Effect on worst station at 16,000 |
|---|---|---|---|---|---|
| **H1** charge time vs missing charge | Code: current-limited constant-current charging at 0.5 C, tapering above 90 %. Measured on completed sessions: start < 10 % takes 2.3 h, 30-50 % takes 1.5 h, 50-70 % takes 1.1 h, 70-90 % takes 0.7-0.8 h, >= 90 % takes 0.35 h. | **Not a bug.** Time scales with the missing charge. | none | none | none |
| **H2** chargers per pack 0.35 vs 1.0 | 5,000 packs: stranded first attempts fall from 58-61 % to 12.6-20.9 %, and charger busy time from 88 % to 38-44 %. 16,000 packs: no change (station 4 stays at 4.5 %). | **Assumption** (0.35 is unsourced) and the **binding constraint** at 2.7 packs per driver. | None yet. Per the standing rule, 0.35 stays until mentors give the number; then a registered rerun. Sensitivity only. | 58-61 % -> 12.6-20.9 % | none |
| **H3** charging hours | Code: a session running at closing finishes overnight, but no new pack is plugged in while the shop is shut. At 5,000 packs, about 790 low packs sit unplugged during closed hours (a queue behind full chargers). At 16,000 a few unplugged packs sit beside free chargers (return and rest just before closing, lunch closures). | **Real constraint, mostly a consequence of H2.** Behind full chargers, plugging at closing cannot help. With 1.0 chargers per pack every shelf pack already sits on a charger. | None now. "Staff plug at closing" would be an assumption with little effect at 0.35. | small (charges possible go from ~6,050 to ~9,700 only if packs could be plugged 24 h, which is not realistic for staffed shops) | none |
| **H4** retries | Code: a stranded driver may try again after 10 min (`drivers.min_minutes_between_swaps`). The probe counts every attempt as a visit. At 5,000 packs, retries are 61-64 % of attempts; that explains the "280 visits per station-day". At 16,000 they are 1 %. | **Bug in the metric** (retries counted as demand). The 10 min retry is an assumption; drivers who give up or wait are not modelled. | Register before use: failed-visit rates, visits per station-day and N_min count a stranding episode once (its first attempt); retries are reported separately. No source needed (definition). | the reported rate falls from 98.7 % to 58-61 % (honest number; does not fix the collapse) | station 4: 4.5 % counted per first attempt (the probe counted 4.4 % at the worst station, st 27, in the N_min run) |
| **H5** small stations stuck at 4-5 % | Station 4 at 16,000 packs: 271 shelf packs, 95 chargers, turnover 0.4 a day, never fewer than 2 ready while open. **Every stranding is at 08:04-08:28 or 14:15-14:42**, on 6 of 7 days, both candidate shops tried (18/18). That is the opening-time jitter (20 min) and the lunch closure (45 min, 30 % of shops). Stations 27 and 36 show the same pattern. 49 % / 71 % of all strandings fall at a shop that was shut at the hour mark. Neighbours do not absorb them, because nearby shops are shut too. The 95 % CI for station 4 is 2.9-7.0 % (18 events), so its failures are clustered, not random noise. | **Not stock.** It comes from v4 timing: threshold-timed swaps send drivers at 08:00 and at lunch, and a shut shop counts as a failed visit. A real driver who finds a shop shut for a few minutes would wait or come back; the sim strands him. This is a **modelling gap + metric definition**, not a stocking-rule artifact. | Register before use (assumption): a driver who finds a shop shut that opens within 30 min waits there (counted as queue / driver minutes, not as failure). A stranding at a shut shop is reported as a wasted trip, separate from "no pack at an open shop". | small (charger-bound) | estimate: station 4 about 2 % if shut-shop strandings drop out (10 of 18 at seed 43 fell at a shop shut at the hour mark; the other 8 also fall at 08:0x-08:2x or 14:1x-14:4x, the jitter and lunch windows); to be measured |
| **H6** early swapping | Charge left at swap (16,000 packs): **subscribers median 51-52 %, 53-54 % of their swaps at >= 50 %**; pay-per-swap median 23 %, 8-9 % at >= 50 %. Each subscriber swap returns a half-full pack, which roughly doubles packs needed per kWh driven. Sources: 2 swaps a day with 60-75 km per swap gives 120-150 km of range, against CEEW's 70-90 km a day. So the sourced figures themselves imply drivers swap with about 40 % left on average. | **Assumption** (+40), consistent with the sourced figures, but it drives the high pack demand. | Keep +40 only if mentors confirm that subscribers swap at about half charge (mentor question Q3). If they swap lower, demand falls and the 2.7 check gets easier. | large but untested (demand-side) | none |

## What the 2.7-packs check can tell us

The 2.7 packs-per-driver ratio is unverified (ADR 024). So the check is a plausibility
test ("the world should not collapse at a ratio a real network reportedly runs"), not a
target.
- v4 collapses at 2.7 **because chargers bind**: 0.35 chargers per stocked pack is
  unsourced, and v4's realistic swap volume (about 3.4 packs per driver-day) outruns it.
- With every shelf slot charging (1.0), v4 does not collapse. It degrades to 13-21 % of
  first attempts stranded, now limited by shelf packs turning over 4 times inside a 14 h
  day.
- Two inputs decide whether 2.7 is comfortable: chargers per pack (mentor question) and
  how early subscribers swap (H6, mentor question). The check cannot settle either one; it
  only says v4 at 0.35 chargers per pack is implausible if 2.7 is right.

## Proposed next steps (to register before use; not applied)

1. **H4 metric fix:** count a stranding episode once; report retries separately.
   Definition only; applies to N_min and every failure metric from then on.
2. **H5 behaviour:** a driver waits up to 30 min for a shop that is about to open or
   reopen (assumption, labelled). Shut-shop strandings are reported as wasted trips,
   separate from no-pack failures.
3. **H2 and H6:** no change until mentors answer. Run both as sensitivities beside the
   headline.
4. Then redo the N_min recheck on v4 with 1 and 2 (diagnostic first, 2 seeds), and only
   then register the headline.
