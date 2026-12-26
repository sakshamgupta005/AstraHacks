# Part 7 offline forecast check

**Development, implemented and measured on training seed 701.** LightGBM reduced
rush-hour mean absolute error by 11.48% versus the seven-day station average.
The nominal 80% interval covered 81.6% of all scored observations. The plan's
85–95% keep criterion was missed. Retain the current forecast for now.

| Model | MAE (packs/hour) | Rush MAE (packs/hour) | P10–P90 coverage |
| --- | ---: | ---: | ---: |
| LightGBM Tweedie | 1.7474 | 5.3755 | 81.60% |
| Seven-day same-hour average | 1.8917 | 6.0727 | 81.11% |
| Same hour last week | 2.2613 | 7.3381 | 85.78% |

Baseline v4, 8008040, Delhi, 2027-02-01 UTC, 21 days, 14,000 packs, 1,852 drivers,
44 stations. The 74,319 swap rows sum to 133,466 packs, matching metadata.
Completed handouts can understate unmet demand. Scoring starts at local midnight
on February 17 after 12 full local fitting days and 3 calibration days.
The first week supplies lag history. Of 5,500 scored station-hours, 627 qualified
as rush using the preceding seven completed local days at each station.
This single training run cannot establish generalization or policy impact.

Reproduce on 707472e with the local export:

    uv run python -m scripts.learn.forecast_backtest data/exports/codex_part7_v4_n14000_s701_21d --train-until 306 --calibration-until 378 --rush-ratio 1.5
