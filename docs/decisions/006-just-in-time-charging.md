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
