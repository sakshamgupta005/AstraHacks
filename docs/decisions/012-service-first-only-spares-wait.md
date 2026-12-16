# ADR 012: Service first, only spare packs wait

Status: accepted (Session 7, A1 attempt 2, 16 Dec 2026). Tuned on seeds 43-52 only.

## Context
Attempt 1 (ADR 011) failed acceptance: Guardian held packs back whenever the forecast
allowed, and when arrivals ran ahead (midday, a neighbour shut, a stock-starved station)
the held packs were not full in time. A reactive valve came too late for a 2-3 h charge.

## Decision (plain language)
At every planning step, per station:
1. **Cover** = P90 demand over the next charge window W (the time a typical returned pack
   takes to reach full) in pairs where pairs dominate (singles for 2W stations), plus a
   margin of 1 pair (`scheduler.service_first_margin`).
2. **Ready soon** = full packs + packs that will be full within W if charged now, using
   the station's chargers (packs queue for a free charger, fullest first).
3. Waiting packs are put on charge **now, at full rate**, fullest first, until ready-soon
   reaches the cover. That is baseline behaviour for those packs.
4. Only packs beyond the cover are planned just in time. Their deadlines come from the P90
   cumulative need, so the j-th pack is due when the P90 count reaches j (the early, P10,
   arrival time of that demand), at the start of its hour. Pair readiness still needs both
   packs full (ADR 010).
5. **No spare packs = baseline.** The plan then starts every waiting pack now (logged as
   a "baseline hour").
6. The attempt-1 valve (one charge window ahead) stays as a backstop; both are logged.
7. A station not seen open at all today, half an hour into its hours, is treated as closed
   for the day: its whole day of demand moves to its neighbour (lunch-length closures
   still move two hours).

## Tuning (seeds 43-52, Delhi v2, 5k x 7 d)
Partial swaps per 1k pair-swaps: baseline 18.8 (3.8-45.2), Guardian 21.9 (4.2-44.0); wear
cut 31.4 % (30.0-32.9). Margin 2 gave 23.6 and 31.3 %: no better, so the margin stays 1.
