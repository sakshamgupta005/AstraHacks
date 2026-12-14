"""Demand forecast, per-pack station plan, and the latest published experiment."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from bg.common.config import load_params
from bg.forecast.service import fleet_forecast
from bg.scheduler.actions import station_actions
from bg.scheduler.core import SchedulerConfig

router = APIRouter(tags=["planning"])


def _station(f: dict, station_id: str) -> int:
    i = f["idx"].get(station_id)
    if i is None:
        raise HTTPException(404, f"station {station_id} not found")
    return i


@router.get("/forecast/stations/{station_id}")
async def station_forecast(
    station_id: str, request: Request, horizon_h: float = Query(4, gt=0, le=24)
) -> dict[str, Any]:
    f = await fleet_forecast(request.app.state.pg, horizon_h)
    i = _station(f, station_id)
    now = f["now"]
    return {
        "station_id": station_id,
        "from": now.isoformat() if now else None,
        "horizon_h": horizon_h,
        "swaps_p50": round(float(f["p50"][i]), 2),
        "swaps_p90": round(float(f["p90"][i]), 2),
        "signals": {
            "habit": round(float(f["habit"][i]), 2),
            "live_next_hour": round(float(f["live"][i]), 2),
            "naive_same_hours_yesterday": round(float(f["naive"][i]), 2),
        },
        "inputs": {
            "history_days": f["days"],
            "vehicles_moving_fleetwide": f.get("vehicles_moving", 0),
        },
        "method": (
            "P50 = b_live x live + b_habit x habit for the first hour, habit after; "
            "P90 = P50 + 1.28 x sqrt(phi x P50 + phi0). Live: packs in vehicles, their drain "
            "and each driver's usual swap SoC and station. Fitted on simulated data (dev seed)."
        ),
    }


async def shelf_packs(r, station_id: str) -> list[dict]:
    members = await r.zrevrange(f"station:{station_id}:shelf", 0, -1, withscores=True)
    pipe = r.pipeline(transaction=False)
    for b, _ in members:
        pipe.hget(f"battery:{b}", "state")
    states = await pipe.execute() if members else []
    return [
        {"battery_id": b, "soc_pct": float(soc), "state": s or "ON_SHELF"}
        for (b, soc), s in zip(members, states, strict=True)
    ]


async def build_station_plan(request: Request, station_id: str) -> dict[str, Any]:
    """The simulator's planner (bg.scheduler.core.plan_station) on live shelf state."""
    params = load_params()
    f = await fleet_forecast(request.app.state.pg)
    i = _station(f, station_id)
    now = f["now"]
    if now is None:
        raise HTTPException(409, "no swaps in the database yet: nothing to plan from")
    packs = await shelf_packs(request.app.state.redis, station_id)
    st = f["stations"][i]
    cfg = SchedulerConfig.from_params(params)
    plan, actions = station_actions(
        packs,
        f["hourly"][i],
        int(st["n_chargers"]),
        now,
        cfg,
        float(params("charging.full_soc_pct")),
    )
    summary: dict[str, int] = {}
    for a in actions:
        summary[a["action"]] = summary.get(a["action"], 0) + 1
    open_h, close_h = float(f["open_h"][i]), float(f["close_h"][i])
    return {
        "station_id": station_id,
        "at": now.isoformat(),
        "open": bool(open_h <= f["local_h"] < close_h),
        "hours_local": [open_h, close_h],
        "mode": plan.mode,
        "reason": plan.reason,
        "need_by_hour": plan.need.astype(int).tolist(),
        "supply_by_hour": plan.supply.astype(int).tolist(),
        "summary": summary,
        "packs": actions,
    }


@router.get("/stations/{station_id}/plan")
async def station_plan(station_id: str, request: Request) -> dict[str, Any]:
    return await build_station_plan(request, station_id)


@router.get("/experiments/latest")
async def latest_experiment(request: Request) -> dict[str, Any]:
    row = await request.app.state.pg.fetchrow(
        "SELECT experiment_id, name, created_at, payload FROM experiments "
        "ORDER BY created_at DESC LIMIT 1"
    )
    if row is None:
        raise HTTPException(404, "no experiment published (scripts/publish_experiment.py)")
    payload = row["payload"]
    return {
        "experiment_id": row["experiment_id"],
        "name": row["name"],
        "created_at": row["created_at"].isoformat(),
        "results": json.loads(payload) if isinstance(payload, str) else payload,
    }
