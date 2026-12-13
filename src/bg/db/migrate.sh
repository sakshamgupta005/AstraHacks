#!/bin/sh
# Apply src/bg/db/migrations/*.sql in name order, once each. Safe to re-run.
# Run by the `migrate` service in docker-compose.yml (PG* env vars set there).
set -eu

until pg_isready -q; do sleep 1; done

psql -v ON_ERROR_STOP=1 -q -c "CREATE TABLE IF NOT EXISTS schema_migrations (
  version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"

for f in /db/migrations/*.sql; do
  v=$(basename "$f")
  done_already=$(psql -tAq -c "SELECT 1 FROM schema_migrations WHERE version = '$v'")
  if [ "$done_already" = "1" ]; then
    echo "skip  $v"
    continue
  fi
  echo "apply $v"
  psql -v ON_ERROR_STOP=1 -q \
       -v retention_days="${TELEMETRY_RETENTION_DAYS:-90}" \
       -f "$f"
  psql -v ON_ERROR_STOP=1 -q -c "INSERT INTO schema_migrations (version) VALUES ('$v')"
done
echo "migrations up to date"
