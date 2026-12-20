#!/bin/sh
# Run a jobs file (one part1_probe.py argument line per job) with N workers, skipping any
# job whose --out already has meta.json, so a batch resumes after a crash or shutdown.
#   sh scripts/run_jobs.sh data/sim_v2/s10/fr/jobs.txt 10
jobs="$1"; n="${2:-1}"
grep -v '^$' "$jobs" | xargs -P "$n" -L 1 sh -c '
  out=$(echo "$*" | sed -n "s/.*--out \([^ ]*\).*/\1/p")
  [ -f "$out/meta.json" ] && exit 0
  uv run python scripts/part1_probe.py "$@" > /dev/null 2>&1 || echo "FAIL $*"
' _
