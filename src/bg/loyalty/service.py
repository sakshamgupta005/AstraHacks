"""Loyalty on the database: intents, the append-only coin ledger, offers and redemptions.
Rules are `bg.loyalty.rules` (the same ones the simulator uses)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from bg.common.config import load_params, load_sim_config
from bg.loyalty.rules import LoyaltyParams, intent_outcome, reliability

_LP: LoyaltyParams | None = None


def lp() -> LoyaltyParams:
    global _LP
    if _LP is None:
        _LP = LoyaltyParams.from_params(load_params())
    return _LP


def _tz() -> timedelta:
    return timedelta(hours=float(load_sim_config()["world"]["timezone_offset_hours"]))


async def clock(pg) -> datetime:
    """System time: the latest swap (fast-forward data lives in the past), else wall time."""
    t = await pg.fetchval("SELECT max(ts) FROM swaps")
    return t or datetime.now(UTC)


async def credit(
    conn,
    key: str,
    driver: str,
    ts: datetime,
    coins: int,
    kind: str,
    reason: str,
    ref: str | None = None,
) -> int:
    """Idempotent credit capped per driver per local day. Returns coins credited."""
    day = (ts + _tz()).date()
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", driver)
    earned = await conn.fetchval(
        "SELECT coalesce(sum(coins), 0) FROM coin_txns "
        "WHERE driver_id = $1 AND local_day = $2 AND coins > 0",
        driver,
        day,
    )
    got = max(min(coins, lp().daily_cap - int(earned)), 0)
    if got <= 0:
        return 0
    status = await conn.execute(
        "INSERT INTO coin_txns (idem_key, driver_id, ts, local_day, coins, kind, reason, ref) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT (idem_key) DO NOTHING",
        key,
        driver,
        ts,
        day,
        got,
        kind,
        reason,
        ref,
    )
    return got if status.endswith("1") else 0


async def create_intent(pg, driver: str, station: str, expected_at: datetime) -> dict[str, Any]:
    now = await clock(pg)
    lead = (expected_at - now).total_seconds()
    if lead < 0:
        raise ValueError("expected time is in the past")
    eligible = lead >= lp().min_lead_s
    iid = f"INT-{uuid.uuid4().hex[:12]}"
    async with pg.acquire() as c, c.transaction():
        await c.execute(
            "UPDATE intents SET status = 'cancelled', settled_at = $2 "
            "WHERE driver_id = $1 AND status = 'open'",
            driver,
            now,
        )  # one open intent per driver: a new ping replaces the old one
        await c.execute(
            "INSERT INTO intents (intent_id, driver_id, station_id, expected_at, created_at, "
            "coins_eligible) VALUES ($1, $2, $3, $4, $5, $6)",
            iid,
            driver,
            station,
            expected_at,
            now,
            eligible,
        )
    return {
        "intent_id": iid,
        "driver_id": driver,
        "station_id": station,
        "expected_at": expected_at.isoformat(),
        "created_at": now.isoformat(),
        "coins_eligible": eligible,
        "note": None if eligible else "made < 10 min ahead: no coins (anti-gaming rule)",
    }


async def cancel_intent(pg, driver: str, intent_id: str) -> bool:
    now = await clock(pg)
    st = await pg.execute(
        "UPDATE intents SET status = 'cancelled', settled_at = $3 "
        "WHERE intent_id = $1 AND driver_id = $2 AND status = 'open'",
        intent_id,
        driver,
        now,
    )
    return st.endswith("1")


async def settle_intents(pg, now: datetime | None = None) -> dict[str, int]:
    """Settle open intents whose window has started: kept (swap at X within +/- window of T,
    coins if eligible) or missed (another station, or no swap by the end of the window)."""
    now = now or await clock(pg)
    w = timedelta(seconds=lp().window_s)
    rows = await pg.fetch(
        "SELECT intent_id, driver_id, station_id, expected_at, created_at, coins_eligible "
        "FROM intents WHERE status = 'open' AND expected_at <= $1::timestamptz + $2::interval",
        now,
        w,
    )
    out = {"kept": 0, "missed": 0, "coins": 0}
    for r in rows:
        sw = await pg.fetchrow(
            "SELECT swap_id, ts, station_id FROM swaps WHERE driver_id = $1 AND ts > $2 "
            "AND ts >= $3 AND ts <= $4 ORDER BY ts LIMIT 1",
            r["driver_id"],
            r["created_at"],
            r["expected_at"] - w,
            r["expected_at"] + w,
        )
        if sw is None and now <= r["expected_at"] + w:
            continue  # window still open
        async with pg.acquire() as c, c.transaction():
            if sw is None:
                kept, coins = False, 0
            else:
                kept, coins, why = intent_outcome(
                    r["station_id"],
                    r["expected_at"].timestamp(),
                    r["created_at"].timestamp(),
                    sw["station_id"],
                    sw["ts"].timestamp(),
                    lp(),
                )
            claimed = await c.fetchval(
                "UPDATE intents SET status = $2, settled_at = $3, swap_id = $4 "
                "WHERE intent_id = $1 AND status = 'open' RETURNING intent_id",
                r["intent_id"],
                "kept" if kept else "missed",
                now,
                sw["swap_id"] if sw else None,
            )
            if claimed is None:
                continue  # cancelled or settled by someone else meanwhile
            if kept and r["coins_eligible"] and coins:
                out["coins"] += await credit(
                    c,
                    f"intent:{r['intent_id']}",
                    r["driver_id"],
                    sw["ts"],
                    coins,
                    "intent",
                    why,
                    r["intent_id"],
                )
        out["kept" if kept else "missed"] += 1
    return out


async def reliabilities(pg, drivers: list[str]) -> dict[str, float]:
    rows = await pg.fetch(
        "SELECT driver_id, count(*) FILTER (WHERE status = 'kept') AS k, "
        "count(*) FILTER (WHERE status IN ('kept', 'missed')) AS m "
        "FROM intents WHERE driver_id = ANY($1) GROUP BY driver_id",
        drivers,
    )
    got = {r["driver_id"]: reliability(r["k"], r["m"], lp().prior) for r in rows}
    return {d: got.get(d, reliability(0, 0, lp().prior)) for d in drivers}


async def forecast_intents(pg, now: datetime, horizon_h: float) -> list[tuple[str, float, float]]:
    """Open intents within the horizon: (station_id, hours from now, reliability weight)."""
    rows = await pg.fetch(
        "SELECT driver_id, station_id, expected_at FROM intents "
        "WHERE status = 'open' AND expected_at >= $1 AND expected_at < $2",
        now,
        now + timedelta(hours=horizon_h),
    )
    rel = await reliabilities(pg, list({r["driver_id"] for r in rows}))
    return [
        (r["station_id"], (r["expected_at"] - now).total_seconds() / 3600, rel[r["driver_id"]])
        for r in rows
    ]


async def balance(pg, driver: str) -> int:
    return int(
        await pg.fetchval(
            "SELECT coalesce(sum(coins), 0) FROM coin_txns WHERE driver_id = $1", driver
        )
    )


async def ensure_offers(pg) -> None:
    """Seed the offer catalogue at every station (partner shop) once."""
    if await pg.fetchval("SELECT count(*) FROM offers"):
        return
    st = [r["station_id"] for r in await pg.fetch("SELECT station_id FROM stations")]
    rows = [
        (
            f"OFF-{s}-{k}",
            s,
            o["name"],
            int(o["coins"]),
            float(o["discount_rupees"]),
            float(o["basket_rupees"]),
        )
        for s in st
        for k, o in enumerate(lp().offers)
    ]
    await pg.executemany(
        "INSERT INTO offers (offer_id, station_id, name, coins, discount_rupees, basket_rupees) "
        "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT DO NOTHING",
        rows,
    )


async def redeem(pg, driver: str, offer_id: str, key: str | None = None) -> dict[str, Any]:
    """Spend coins on a partner offer. `key` makes a retried request idempotent."""
    now = await clock(pg)
    key = f"redeem:{driver}:{(key or uuid.uuid4().hex)[:100]}"
    async with pg.acquire() as c, c.transaction():
        await c.execute("SELECT pg_advisory_xact_lock(hashtext($1))", driver)
        prev = await c.fetchrow("SELECT ref FROM coin_txns WHERE idem_key = $1", key)
        if prev:
            return {"redemption_id": prev["ref"], "duplicate": True}
        o = await c.fetchrow("SELECT * FROM offers WHERE offer_id = $1 AND active", offer_id)
        if o is None:
            raise LookupError(f"offer {offer_id} not found")
        bal = await c.fetchval(
            "SELECT coalesce(sum(coins), 0) FROM coin_txns WHERE driver_id = $1", driver
        )
        if bal < o["coins"]:
            raise ValueError(f"balance {bal} < {o['coins']} coins")
        rid = f"RED-{uuid.uuid4().hex[:12]}"
        await c.execute(
            "INSERT INTO coin_txns (idem_key, driver_id, ts, local_day, coins, kind, reason, ref) "
            "VALUES ($1, $2, $3, $4, $5, 'redeem', $6, $7)",
            key,
            driver,
            now,
            (now + _tz()).date(),
            -o["coins"],
            o["name"],
            rid,
        )
        await c.execute(
            "INSERT INTO redemptions VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
            rid,
            driver,
            offer_id,
            o["station_id"],
            now,
            o["coins"],
            o["discount_rupees"],
            o["basket_rupees"],
        )
    return {
        "redemption_id": rid,
        "offer": o["name"],
        "coins": o["coins"],
        "discount_rupees": o["discount_rupees"],
        "balance": int(bal) - o["coins"],
    }


async def metrics(pg) -> dict[str, Any]:
    it = await pg.fetchrow(
        "SELECT count(*) FILTER (WHERE status = 'kept') AS kept, "
        "count(*) FILTER (WHERE status = 'missed') AS missed, "
        "count(*) FILTER (WHERE status = 'open') AS open, count(DISTINCT driver_id) AS drivers "
        "FROM intents"
    )
    c = await pg.fetchrow(
        "SELECT coalesce(sum(coins) FILTER (WHERE coins > 0), 0) AS issued, "
        "coalesce(-sum(coins) FILTER (WHERE coins < 0), 0) AS spent, "
        "count(DISTINCT (driver_id, local_day)) FILTER (WHERE coins > 0) AS driver_days "
        "FROM coin_txns"
    )
    r = await pg.fetchrow(
        "SELECT count(*) AS n, coalesce(sum(discount_rupees), 0) AS disc, "
        "coalesce(sum(basket_rupees), 0) AS sales FROM redemptions"
    )
    settled = it["kept"] + it["missed"]
    return {
        "intents": dict(it) | {"kept_rate": round(it["kept"] / settled, 3) if settled else None},
        "coins_issued": int(c["issued"]),
        "coins_spent": int(c["spent"]),
        "coins_per_earning_driver_day": round(int(c["issued"]) / max(c["driver_days"], 1), 2),
        "redemptions": r["n"],
        "partner_discount_rupees": float(r["disc"]),
        "partner_sales_driven_rupees": float(r["sales"]),
        "battery_smart_cost_rupees": 0.0,
        "note": "discounts are shop-funded; partner sales use assumed basket values",
    }
