-- Dynamic fleet (Day 4 review): packs are commissioned, moved and retired at runtime.
-- Retired packs keep every row of history; status says they are out of service.
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'ACTIVE';
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS retired_at timestamptz;
ALTER TABLE batteries ADD COLUMN IF NOT EXISTS retire_reason text;

CREATE TABLE IF NOT EXISTS fleet_events (
    ts          timestamptz NOT NULL,
    kind        text NOT NULL,  -- commission | flag | retire | move
    battery_id  text NOT NULL,
    station_id  text,
    reason      text
);
CREATE INDEX IF NOT EXISTS fleet_events_ts_idx ON fleet_events (ts DESC);
