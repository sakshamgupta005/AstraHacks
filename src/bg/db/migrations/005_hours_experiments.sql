-- Day 3: per-station opening hours (24-hour stations: 0-24) and published experiment results.
ALTER TABLE stations ADD COLUMN IF NOT EXISTS open_hour_local  double precision NOT NULL DEFAULT 8;
ALTER TABLE stations ADD COLUMN IF NOT EXISTS close_hour_local double precision NOT NULL DEFAULT 22;

CREATE TABLE IF NOT EXISTS experiments (
    experiment_id text PRIMARY KEY,
    created_at    timestamptz NOT NULL DEFAULT now(),
    name          text NOT NULL,
    payload       jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS experiments_created_idx ON experiments (created_at DESC);
