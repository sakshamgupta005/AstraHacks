#!/bin/sh
# Headline re-run batch (20k packs x 14 days, report seed 1042): May and December, baseline,
# scheduler and 60 % advisory, then forecast eval and publish to /v1/experiments/latest.
# QUEUED, NOT RUN: start it only when the user says "run headline" (several hours on the dev laptop).
set -eu
P=${PYTHON:-python}
for start in 2026-05-01 2026-12-01; do
  sfx=""; [ "$start" = 2026-12-01 ] && sfx="_dec"
  $P scripts/proof_run.py --seed 1042 --start "$start" --policy baseline --tag "h5${sfx}_baseline"
  $P scripts/proof_run.py --seed 1042 --start "$start" --policy scheduler --tag "h5${sfx}_scheduler"
  $P scripts/proof_run.py --seed 1042 --start "$start" --policy scheduler --compliance 0.6 --tag "h5${sfx}_advisory60"
done
for d in data/proof/seed1042_h5*; do $P scripts/forecast_eval.py "$d" >/dev/null 2>&1 || true; $P scripts/proof_eval.py "$d"; done
$P scripts/publish_experiment.py --name day4-review-headline data/proof/seed1042_h5*
