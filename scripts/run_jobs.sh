#!/bin/sh
# Run a jobs file (one part1_probe.py argument line per job) with N workers, skipping any
# job whose --out already has meta.json, so a batch resumes after a crash or shutdown.
#   sh scripts/run_jobs.sh data/sim_v2/s10/fr/jobs.txt 10
#   sh scripts/run_jobs.sh JOBS 10 "-m bg.brain.smoke"   (brain-wrapped runs)
jobs="$1"; n="${2:-1}"; export RUNNER="${3:-scripts/part1_probe.py}"
grep -v '^$' "$jobs" | xargs -P "$n" -L 1 sh -c '
  out=$(echo "$*" | sed -n "s/.*--out \([^ ]*\).*/\1/p")
  [ -f "$out/meta.json" ] && exit 0
  uv run python $RUNNER "$@" > /dev/null 2>&1 || echo "FAIL $*"
' _
