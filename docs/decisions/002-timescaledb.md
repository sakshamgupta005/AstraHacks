# ADR-002: TimescaleDB for history

**Status:** accepted (Day 1)

## Context
Telemetry is append-only time series (~144M rows/day at 50k batteries × 30 s). The ledger
and forecasts also join it with relational data (stations, drivers, swaps).

## Decision
Use **TimescaleDB on Postgres 16**.

## Why
- Hypertables with daily chunks keep inserts fast and make dropping old data cheap.
- Native columnar compression (segment by `battery_id`) shrinks older data a lot.
- Continuous aggregates give us 5-minute rollups that survive raw-data retention.
- It is still Postgres: plain SQL joins with static tables, asyncpg `COPY`, standard tooling.

## Alternatives
- **ClickHouse:** faster scans, but weaker upserts/joins and a second query dialect.
- **InfluxDB:** good for metrics, awkward for relational joins and the ledger's SQL.
- **Plain Postgres:** works at small scale, but no compression/retention/rollups for free.

## Consequences
- A unique index must include the time column, so dedupe is on `(battery_id, ts)`.
- `COPY` can't do `ON CONFLICT`, so we COPY into a staging table then `INSERT … SELECT …
  ON CONFLICT DO NOTHING`.
