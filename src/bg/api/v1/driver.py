"""Driver view: current pack, nearby stations with ready packs, intents, coins, offers."""

from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import AwareDatetime, BaseModel

from bg.api.auth import require
from bg.api.v1.common import Page, page
from bg.common.config import load_params
from bg.loyalty import service as loy

router = APIRouter(prefix="/v1/driver", tags=["v1: driver"], dependencies=[require("driver")])


class IntentIn(BaseModel):
    station_id: str
    expected_at: AwareDatetime


class RedeemIn(BaseModel):
    offer_id: str


def _km(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = (
        math.sin((lat2 - lat1) * p / 2) ** 2
        + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(a))


def health_band(soh: float | None) -> str | None:
    if soh is None:
        return None
    a, b = load_params()("views.health_bands")
    return "A" if soh >= a else "B" if soh >= b else "C"


async def _driver(pg, driver_id: str):
    d = await pg.fetchrow("SELECT * FROM drivers WHERE driver_id = $1", driver_id)
    if d is None:
        raise HTTPException(404, f"driver {driver_id} not found")
    return d


async def nearby(app, lat: float, lon: float, n: int = 5) -> list[dict[str, Any]]:
    pg, r = app.state.pg, app.state.redis
    full = float(load_params()("charging.full_soc_pct"))
    now = await loy.clock(pg)
    st = await pg.fetch(
        "SELECT station_id, lat, lon, open_hour_local, close_hour_local FROM stations"
    )
    tz_h = loy._tz().total_seconds() / 3600
    lh = ((now.timestamp() / 3600) + tz_h) % 24
    rows = sorted(st, key=lambda s: _km(lat, lon, s["lat"], s["lon"]))[:n]
    pipe = r.pipeline(transaction=False)
    for s in rows:
        pipe.zcount(f"station:{s['station_id']}:shelf", full, "+inf")
    ready = await pipe.execute() if rows else []
    return [
        {
            "station_id": s["station_id"],
            "km": round(_km(lat, lon, s["lat"], s["lon"]), 2),
            "lat": s["lat"],
            "lon": s["lon"],
            "ready_packs": int(k),
            "open_now": bool(s["open_hour_local"] <= lh < s["close_hour_local"]),
        }
        for s, k in zip(rows, ready, strict=True)
    ]


@router.get("/{driver_id}", summary="Driver home: pack, nearby stations, coins")
async def driver_view(driver_id: str, request: Request) -> dict[str, Any]:
    app = request.app
    pg, r = app.state.pg, app.state.redis
    d = await _driver(pg, driver_id)
    sw = await pg.fetchrow(
        "SELECT battery_out_id, ts, station_id FROM swaps WHERE driver_id = $1 "
        "ORDER BY ts DESC LIMIT 1",
        driver_id,
    )
    pack = None
    lat = lon = None
    if sw:
        h = await r.hgetall(f"battery:{sw['battery_out_id']}")
        soh = float(h["bms_soh_pct"]) if h.get("bms_soh_pct") else None
        pack = {
            "battery_id": sw["battery_out_id"],
            "soc_pct": float(h["soc_pct"]) if h.get("soc_pct") else None,
            "soh_pct": soh,
            "health_band": health_band(soh),
            "since": sw["ts"].isoformat(),
        }
        lat = float(h["lat"]) if h.get("lat") else None
        lon = float(h["lon"]) if h.get("lon") else None
    if lat is None:
        home = await pg.fetchrow(
            "SELECT lat, lon FROM stations WHERE station_id = $1", d["home_station_id"]
        )
        lat, lon = home["lat"], home["lon"]
    intent = await pg.fetchrow(
        "SELECT intent_id, station_id, expected_at, coins_eligible FROM intents "
        "WHERE driver_id = $1 AND status = 'open' ORDER BY created_at DESC LIMIT 1",
        driver_id,
    )
    return {
        "driver_id": driver_id,
        "segment": d["segment"],
        "home_station_id": d["home_station_id"],
        "pack": pack,
        "location": {"lat": lat, "lon": lon},
        "nearby_stations": await nearby(app, lat, lon),
        "open_intent": dict(intent) if intent else None,
        "coins": {
            "balance": await loy.balance(pg, driver_id),
            "reliability": (await loy.reliabilities(pg, [driver_id]))[driver_id],
        },
    }


@router.post("/{driver_id}/intents", status_code=201, summary="I'll swap at X around T")
async def create_intent(driver_id: str, body: IntentIn, request: Request) -> dict[str, Any]:
    """Coins are paid only if the swap happens at that station within ±20 min of T, and
    only for intents made at least 10 min ahead. No-shows lower the driver's reliability,
    which is the weight their intents get in the forecast."""
    pg = request.app.state.pg
    await _driver(pg, driver_id)
    if not await pg.fetchval("SELECT 1 FROM stations WHERE station_id = $1", body.station_id):
        raise HTTPException(404, f"station {body.station_id} not found")
    try:
        return await loy.create_intent(pg, driver_id, body.station_id, body.expected_at)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.delete("/{driver_id}/intents/{intent_id}", summary="Cancel an open intent")
async def cancel_intent(driver_id: str, intent_id: str, request: Request) -> dict[str, Any]:
    if not await loy.cancel_intent(request.app.state.pg, driver_id, intent_id):
        raise HTTPException(404, "no open intent with that id for this driver")
    return {"intent_id": intent_id, "status": "cancelled"}


@router.get("/{driver_id}/coins", summary="Coin balance and history")
async def coins(driver_id: str, request: Request, p: Page) -> dict[str, Any]:
    pg = request.app.state.pg
    total = await pg.fetchval("SELECT count(*) FROM coin_txns WHERE driver_id = $1", driver_id)
    rows = await pg.fetch(
        "SELECT ts, coins, kind, reason, ref FROM coin_txns WHERE driver_id = $1 "
        "ORDER BY ts DESC, txn_id DESC LIMIT $2 OFFSET $3",
        driver_id,
        p.limit,
        p.offset,
    )
    items = [dict(x) | {"ts": x["ts"].isoformat()} for x in rows]
    return {"balance": await loy.balance(pg, driver_id)} | page(items, p, total)


@router.get("/{driver_id}/offers", summary="Partner offers near me")
async def offers(driver_id: str, request: Request) -> dict[str, Any]:
    app = request.app
    pg = app.state.pg
    view = await driver_view(driver_id, request)
    await loy.ensure_offers(pg)
    ids = [s["station_id"] for s in view["nearby_stations"]]
    rows = await pg.fetch(
        "SELECT * FROM offers WHERE station_id = ANY($1) AND active ORDER BY coins", ids
    )
    bal = view["coins"]["balance"]
    return {
        "balance": bal,
        "offers": [dict(o) | {"affordable": o["coins"] <= bal} for o in rows],
        "note": "discounts are funded by the partner shop that hosts the station",
    }


@router.post("/{driver_id}/redeem", summary="Spend coins on a partner offer")
async def redeem(
    driver_id: str,
    body: RedeemIn,
    request: Request,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    try:
        return await loy.redeem(request.app.state.pg, driver_id, body.offer_id, idempotency_key)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/{driver_id}/nudges/rules", summary="The rules of every nudge (always optional)")
async def nudge_rules(driver_id: str) -> dict[str, Any]:
    from bg.loyalty.nudges import NudgeParams

    p = load_params()
    n = NudgeParams.from_params(p)
    return {
        "optional": True,
        "daily_cap_coins": n.daily_cap,
        "offers": [
            {
                "type": "alternative_station",
                "coins": n.alt_coins,
                "when": "your usual station has no full pack and the nearest one does; "
                "never while your usual station has a full pack",
            },
            {
                "type": "swap_before_rush",
                "coins": n.rush_coins,
                "when": f"your pack is within {n.rush_soc_margin:g} points of your usual swap "
                f"level, the next hour is a rush at your station, and it has at least "
                f"{n.rush_min_ready} full packs now",
            },
            {
                "type": "partial_pack_now",
                "coins": int(p("partial_offer.coins")),
                "when": "no full pack is ready: a pack of at least "
                f"{p('partial_offer.min_soc_pct'):g} % now, or wait for a full one; "
                "the shop screen shows the same offer",
            },
        ],
        "learning": "we stop asking if you keep saying no (your acceptance rate, with a prior)",
    }
