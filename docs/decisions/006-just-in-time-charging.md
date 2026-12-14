# ADR-006: Just-in-time charging all day, not only overnight

**Status:** accepted (Day 3; approved)

## Context
Calendar ageing at 100 % SoC is 2.3–3.3× that at a 20–30 % returned SoC (Schimpe 2018,
Eq. 9; `docs/savings.md`), and the shelf is where most wear happens. With stations
closed 22:00–08:00, the obvious fix is to plan overnight charging so packs reach full
just before opening, instead of sitting full from closing time.

## What we tried first: overnight-only scheduling (it failed)
The first scheduler behaved like the baseline while open. At closing it took packs off
chargers and charged them backwards from opening. On the 2k-pack, 3-day smoke run
(seed 7), overnight shelf wear (truth) went from 20.66 to 19.41 SoH points: **−6 %**.

Why it failed: **the packs that sit full all night are not charged at night.** They became
full during the afternoon and evening. A station holds more packs than it hands out
before closing (2k smoke world: ~105 packs in stock per station against ~140 swaps a day),
so the baseline charges everything as it comes back, and the surplus is already full long
before 22:00. In a world started at 21:00, 3,290 of the overnight full-pack-hours came from
packs full at closing, against 894 from packs the scheduler charged overnight.

A version that also held back only in the last 3 h before closing still left most
surplus packs full (same smoke seed, overnight full-SoC wear 19.37 → 18.39, −5 %).

## Decision
Charge **just in time all day**:
- while open, a station keeps full + charging packs ≈ the forecast swaps of the next
  `scheduler.horizon_h` hours (cut at closing) at P90, plus a spare buffer;
- returned packs beyond that wait at their returned SoC;
- at closing, unneeded sessions are paused; overnight, only the packs the morning needs
  are charged, planned backwards from opening.

The same rule gives the evening, overnight and morning behaviour. Hand-out is unchanged
(oldest full first).

## Consequences
- On the 20k / 14-day report seed (Day 3 addendum): all wear −22 %, overnight shelf wear
  −51 %, partial swaps −41 %, 0 stranded. Final numbers are in `docs/progress.md`.
- It depends on the demand forecast. Under-forecasting causes partial swaps; the
  sensitivity table in `docs/savings.md` quantifies this (forecast noise, buffer size).
- Packs are handed out cooler-to-full but are charged closer to hand-out, so they can be
  warmer at hand-out. The ledger books that as charger/road wear, and it is in the
  measured totals.

## Update (Day 3 finish): hard constraints, after the scheduler stranded more drivers

The first forecast-driven version stranded 46 drivers vs the baseline's 15 (5k × 7 d,
seed 1042, 10 % 24-hour stations). All of it at the 24-hour station's morning rush, which
is larger than its whole stock: charging started when the rush entered the 4 h window,
too late for 29 chargers to turn round 83 packs. Diagnosis in `docs/progress.md`.

Rules now (`bg/sim/policies/scheduler.py`):
1. One plan per station, open or closed, from the hourly P90 profile of the next
   `lookahead_h` (12) hours; demand from closed neighbours is in the forecast.
2. Pack deadlines from cumulative P90 + spare; full packs count now, charging packs from
   their ETA; start times backward-filled on the station's chargers.
3. Packs due now start now: the spare buffer is a hard floor while a charger is free.
4. A station that is stock-bound (need > stock + returns it can recharge) or charger-bound
   (> `charger_saturation` of charger throughput) in the lookahead charges every pack at
   once, as the baseline would. Stranding and partial swaps are never traded for wear.

Acceptance (stranded and blocked ≤ baseline, both hour configurations, seeds 1042 and 42)
passes; the wear reduction fell to 26–32 % from the unconstrained version's 31–36 %.
