# ADR 014: Busy and quiet days; live-drain arrivals (T1); charging in steps (T2)

Status: accepted for testing (Session 7, 16 Dec 2026). Tuned on seeds 43-52 only.

## Realism fix: busy and quiet days (simulator, applies to every policy)
Before this, a driver drove the same distance every day apart from minute-to-minute speed
noise, so no driver ever "suddenly drained fast". Now each driver's trip volume for the day
is drawn once a day: lognormal, sd 0.25 (an assumption in sources.yaml,
`trips.day_to_day_sd`). About 1 day in 6 is 25 % or more above his normal. It has its own
random stream, so nothing else in the world changes. It is hidden from Guardian.

## T1: re-forecast the next swap from today's drain (Guardian side, behind the wall)
The forecaster keeps two drain rates per vehicle from telemetry: today's (a fast average)
and his normal (a slow average, ~30 driving hours of memory). Expected arrival = charge
left above his usual swap level / drain. When today's drain is more than 1.25x normal
(`scheduler.t1_busy_ratio`), his expected swap is moved from the hour his normal drain
gives to the earlier hour today's drain gives (one swap, or a pair at pair stations), and
the planner plans for that.

## T2: start spare packs as the need becomes likely (planner, spares only)
Cover packs (ADR 012) still charge at once. Each spare pack, fullest first, starts once the
chance that demand over its own charge time reaches its place in the queue is at least
`scheduler.t2_start`; a charging spare is paused when that chance drops below the start
minus 0.2 (two thresholds, so the charger does not flip on and off). Pauses and the minutes
paused packs wait before restarting are counted.

Finding on the tuning seeds: because the cover already holds P90 + 1 pair, the next spare's
chance within one charge window is almost always below 0.1. So at start thresholds 0.3,
0.5 and 0.7 spares only start when the cover pulls them in, and results do not depend on
the threshold. Frozen at 0.5 for the fresh test.

## Tuning (seeds 43-52, Delhi v2 with busy days, 5k x 7 d)
| run set | wear cut | partial per 1k pairs | stranded |
|---|---|---|---|
| baseline | - | 17.6 (1.8-41.9) | 135 (14-952) |
| frozen planner (434bee0 logic) | 31.1 % | 21.4 | 134 |
| T1 | 30.9 % | 21.6 | 139 |
| T2 at 0.3 / 0.5 / 0.7 | 26.3-26.4 % | 54.9-55.7 | 140-141 |

T1 arrival-time error (minutes, swaps within 12 h): habit only 99, with live drain 66; on
busy days 127 vs 55. T2 pauses: about 6.3 per station-day.
