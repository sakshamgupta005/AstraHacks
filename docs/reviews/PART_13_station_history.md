# Part 13 station history check

**Development, implemented and measured on training seed 701.** The most frequent
station correctly predicted 5,284 of 9,896 eligible next swaps. The registered
home station matched 5,140. Up to three choices covered 8,466. The extra choices
increase coverage, so compare the single-choice results directly.

This is a rolling check on v4 baseline export 8008040, using completed swap
records and registered home stations. Issue one prediction just after each
distinct driver and swap timestamp from February 17 local midnight onward.
Rank by prior frequency including the just-completed swap. Fill a vacant slot
with home when available. Score only the next swap that same local day, requiring
observation through midnight and at least four hours after the check. Frequent
drivers contribute more checks. The timing comparison requires scheduler
arrival logs, absent in this baseline. The Part 13 keep decision remains open.

    uv run python -m scripts.learn.arrival_backtest data/exports/codex_part7_v4_n14000_s701_21d --held-out-from-hour 378 --station-only
