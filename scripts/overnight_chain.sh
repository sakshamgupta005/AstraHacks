#!/bin/sh
# End-of-session chain (Session 5): twin demo recording, then the headline re-run, then
# results to docs/progress.md and the experiments table. Logs to data/overnight.log.
set -eu
PY=${PYTHON:-.venv/Scripts/python.exe}
echo "start $(date)"
$PY scripts/demo_record.py --name full
if [ -n "${MPL_PYTHONPATH:-}" ]; then
  PYTHONPATH="$MPL_PYTHONPATH" ${MPL_PYTHON:-python} scripts/warmup_figures.py demo/recordings/full docs/figures/warmup || true
fi
echo "twin demo done $(date)"
PYTHON=$PY sh scripts/headline_batch.sh
echo "headline done $(date)"
$PY scripts/overnight_report.py demo/recordings/full data/proof/seed1042_h5*
echo "end $(date)"
