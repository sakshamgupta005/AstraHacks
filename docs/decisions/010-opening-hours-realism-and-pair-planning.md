# ADR 010: Drivers know opening hours; the planner counts pairs; 24-hour morning floor

Status: accepted (Session 7, 16 Dec 2026)

## Context
Session 6 (v2, Delhi, 5k x 7 d, seed 42): Guardian's partial swaps rose 59 -> 229 against
baseline, and 66 drivers were stranded under both policies, mostly 06:00-08:30 and at
13:30-14:30. The stories showed why: early starters reached the three 24-hour stations
with nothing left before the 08:00 opening, and drivers drove to stations shut for lunch.

## Decisions
1. **Realism correction (both policies, not tuning).** Drivers know station opening hours
   and the regular lunch breaks (they are fixed, posted, and learned by habit). An early
   starter whose registered station opens after his shift starts tops up at his last
   evening swap so the pack covers the morning commute and the first trips until it opens
   (`(open - start) x average speed + commute`, plus his own threshold); if that needs more
   than 95 %, he relies on a 24-hour station. Surprise closed days stay unknown.
2. **Pair-aware planning.** The share of packs leaving each station as e-rickshaw pairs is
   learned from the swap records (two packs, one driver, one instant). Demand is split into
   pairs and singles: P90 of pair arrivals x 2 plus P90 of singles, spare held in pairs,
   supply rounded down to whole pairs and pair-mates share the earlier deadline where pairs
   are the majority. With no pairs the v1 formula is unchanged.
3. **24-hour morning floor (Guardian).** Before 06:00, each 24-hour station plans to hold
   the busiest 06:00-08:30 window of recent days ready (this includes demand displaced from
   stations that open at 8). At 20:00 Guardian queues an evening notice (text; voice in
   Session 9) to drivers seen moving before their registered station opens.

## Consequences
See docs/progress.md, Session 7: partial swaps and stranding before -> after each step,
on seed 42 (tuning) and 1042 (report). The pair fix passes on seed 42 and fails on 1042;
partial-swap counts at this scale (tens) move a lot with small changes in driver routes.
