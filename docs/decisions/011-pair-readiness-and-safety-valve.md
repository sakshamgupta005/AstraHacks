# ADR 011: Pair readiness counted earlier, demand moved off shut stations, a safety valve

Status: accepted (Session 7 follow-up, 16 Dec 2026). Tuned on seeds 43-47 only.

## What we found
Classifying every Guardian partial swap that baseline did not have (sim ground truth,
seeds 43-47): 75 % were "planned too late" (the pack was charging or queued, its deadline
after the actual arrival), 15 % true stock-outs, 9 % pair splits, 0 % reserve too small.
Pair-share learning was accurate (mean error 0.02). The excess sat at 11:00-13:00 and on
days a neighbouring station was shut.

## Decisions (plain language)
1. **A pack finishing late in the hour doesn't count for that hour at pair stations.**
   Pairs arrive throughout the hour; a pack ready at :40 misses the pairs before it. It now
   counts from the next hour (ready by slot start + 30 min margin).
2. **A station seen shut in its posted hours sends its demand to its neighbour.** Closed
   days and surprise closures are visible on the live status; for the next two hours the
   neighbour is planned for both stations' drivers.
3. **Safety valve.** Every planning step, per station: if full pairs (full singles where
   2W dominate), counting packs that will finish within one charge time, are below the P90
   arrivals over that charge time plus one, the station goes to charge-everything-now
   (baseline behaviour) until it recovers. Each switch is logged with its "because" text,
   e.g. `3 full pairs < P90 next 3 h 4 + 1`.
   - The brief's literal version (full pairs now < P90 of the next 60 min + 1) was tried
     first: it fires constantly under just-in-time stock and, combined with the look-ahead
     version, *raised* Guardian's partial swaps (28.8 vs 22.0 per 1k pairs on 43-47).
     A next-hour check is too late to help: a pack takes ~2-3 h to charge.

## Result on the tuning seeds (43-47)
Partial swaps per 1,000 pair-swaps: baseline 18.0, Guardian 28.7 before -> 22.0 after
(+22 %); acceptance is decided on report seeds 1042-5042 only, after freezing.
