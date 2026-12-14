-- Day 4: loyalty loop (intents, append-only coin ledger, partner offers, redemptions).

CREATE TABLE IF NOT EXISTS intents (
    intent_id      text PRIMARY KEY,
    driver_id      text NOT NULL,
    station_id     text NOT NULL,
    expected_at    timestamptz NOT NULL,
    created_at     timestamptz NOT NULL,
    coins_eligible boolean NOT NULL,          -- false if made < intent_min_lead_min ahead
    status         text NOT NULL DEFAULT 'open'
                   CHECK (status IN ('open', 'kept', 'missed', 'cancelled')),
    settled_at     timestamptz,
    swap_id        text
);
CREATE INDEX IF NOT EXISTS intents_driver_idx ON intents (driver_id, created_at DESC);
CREATE INDEX IF NOT EXISTS intents_open_idx ON intents (expected_at) WHERE status = 'open';

-- Append-only: rows are never updated or deleted. idem_key makes every credit idempotent.
CREATE TABLE IF NOT EXISTS coin_txns (
    txn_id    bigserial PRIMARY KEY,
    idem_key  text NOT NULL UNIQUE,
    driver_id text NOT NULL,
    ts        timestamptz NOT NULL,
    local_day date NOT NULL,
    coins     integer NOT NULL,              -- + earn, - spend
    kind      text NOT NULL CHECK (kind IN ('intent', 'offpeak', 'gentle', 'partial_pack', 'redeem')),
    reason    text NOT NULL,
    ref       text
);
CREATE INDEX IF NOT EXISTS coin_txns_driver_idx ON coin_txns (driver_id, ts DESC);

CREATE TABLE IF NOT EXISTS offers (
    offer_id        text PRIMARY KEY,
    station_id      text NOT NULL,             -- the partner shop hosting the station
    name            text NOT NULL,
    coins           integer NOT NULL CHECK (coins > 0),
    discount_rupees double precision NOT NULL, -- shop-funded
    basket_rupees   double precision NOT NULL, -- assumed partner sale it drives
    active          boolean NOT NULL DEFAULT true
);
CREATE INDEX IF NOT EXISTS offers_station_idx ON offers (station_id);

CREATE TABLE IF NOT EXISTS redemptions (
    redemption_id   text PRIMARY KEY,
    driver_id       text NOT NULL,
    offer_id        text NOT NULL REFERENCES offers (offer_id),
    station_id      text NOT NULL,
    ts              timestamptz NOT NULL,
    coins           integer NOT NULL,
    discount_rupees double precision NOT NULL,
    basket_rupees   double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS redemptions_station_idx ON redemptions (station_id, ts DESC);
