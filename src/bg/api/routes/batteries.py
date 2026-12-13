from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

router = APIRouter(tags=["batteries"])

_TELEMETRY_SQL = """
SELECT ts, soc_pct, voltage_v, current_a, temp_c, bms_soh_pct, cycle_count, state,
       station_id, vehicle_id, lat, lon
FROM telemetry
WHERE battery_id = $1
ORDER BY ts DESC
LIMIT $2
"""


@router.get("/batteries/{battery_id}")
async def get_battery(
    battery_id: str,
    request: Request,
    n: int = Query(20, ge=1, le=500, description="number of recent telemetry rows"),
) -> dict[str, Any]:
    """Live state (Redis) plus the last `n` telemetry rows (TimescaleDB)."""
    live = await request.app.state.redis.hgetall(f"battery:{battery_id}")
    rows = await request.app.state.pg.fetch(_TELEMETRY_SQL, battery_id, n)
    if not live and not rows:
        raise HTTPException(404, f"battery {battery_id} not found")
    return {
        "battery_id": battery_id,
        "live": {k: (v if v != "" else None) for k, v in live.items()} or None,
        "recent": [_clean(dict(r)) for r in rows],
    }


def _clean(row: dict[str, Any]) -> dict[str, Any]:
    """`real` columns come back as float32 noise (52.84000015); round for display."""
    return {k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}
