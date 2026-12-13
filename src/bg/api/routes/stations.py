from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(tags=["stations"])


@router.get("/stations/{station_id}/shelf")
async def station_shelf(station_id: str, request: Request) -> dict[str, Any]:
    """Packs currently at the station (on shelf, charging or cooling), highest SoC first."""
    r = request.app.state.redis
    members = await r.zrevrange(f"station:{station_id}:shelf", 0, -1, withscores=True)
    if not members:
        exists = await request.app.state.pg.fetchval(
            "SELECT 1 FROM stations WHERE station_id = $1", station_id
        )
        if not exists:
            raise HTTPException(404, f"station {station_id} not found")
    pipe = r.pipeline(transaction=False)
    for b, _ in members:
        pipe.hmget(f"battery:{b}", "state", "temp_c", "ts")
    details = await pipe.execute() if members else []
    packs = [
        {"battery_id": b, "soc_pct": soc, "state": d[0], "temp_c": _f(d[1]), "ts": d[2]}
        for (b, soc), d in zip(members, details, strict=True)
    ]
    by_state: dict[str, int] = {}
    for p in packs:
        by_state[p["state"] or "UNKNOWN"] = by_state.get(p["state"] or "UNKNOWN", 0) + 1
    return {"station_id": station_id, "count": len(packs), "by_state": by_state, "packs": packs}


def _f(v: str | None) -> float | None:
    return float(v) if v not in (None, "") else None
