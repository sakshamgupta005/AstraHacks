"""Shop view: one station's shelf as slots, each pack's next action, the hand-over slot,
expected arrivals, care score and alerts."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np
from fastapi import APIRouter, HTTPException, Request

from bg.api.auth import require
from bg.api.v1.common import cached
from bg.common.config import load_params
from bg.common.weather import Weather
from bg.forecast.model import Z90
from bg.forecast.service import fleet_forecast
from bg.scheduler.actions import station_actions
from bg.scheduler.core import SchedulerConfig
from bg.scheduler.offer import OfferParams, partial_offer

router = APIRouter(prefix="/v1/shop", tags=["v1: shop"], dependencies=[require("shop")])

COLOURS = {
    "READY": "green",
    "CHARGING_ON_PLAN": "blue",
    "COOLING": "orange",
    "PULL_FOR_SERVICE": "red",
    "HELD_ON_PLAN": "grey",
}


async def _slots(r, station_id: str, packs: list[str], n_slots: int) -> dict[str, int]:
    """Stable slot numbers: a pack keeps its slot while on the shelf; new packs take the
    lowest free slot (Redis hash `station:{id}:slots`)."""
    key = f"station:{station_id}:slots"
    cur = {b: int(s) for b, s in (await r.hgetall(key)).items()}
    gone = [b for b in cur if b not in set(packs)]
    for b in gone:
        del cur[b]
    used = set(cur.values())
    free = (n for n in range(1, max(n_slots, len(packs)) + 2) if n not in used)
    new = {b: next(free) for b in packs if b not in cur}
    cur |= new
    pipe = r.pipeline(transaction=False)
    if gone:
        pipe.hdel(key, *gone)
    if new:
        pipe.hset(key, mapping=new)
    await pipe.execute()
    return cur


def _local(t: datetime, tz: timedelta) -> str:
    return (t + tz).strftime("%H:%M")


async def shop_view(app, station_id: str) -> dict[str, Any]:
    params = load_params()
    pg, r = app.state.pg, app.state.redis
    st = await pg.fetchrow("SELECT * FROM stations WHERE station_id = $1", station_id)
    if st is None:
        raise HTTPException(404, f"station {station_id} not found")
    f = await cached("fleet_forecast", 30.0, lambda: fleet_forecast(pg))  # scheduler cadence
    now = f["now"]
    if now is None:
        raise HTTPException(409, "no swaps in the database yet")
    i = f["idx"][station_id]
    tz = f["tz"]
    full = float(params("charging.full_soc_pct"))
    members = await r.zrevrange(f"station:{station_id}:shelf", 0, -1, withscores=True)
    pipe = r.pipeline(transaction=False)
    for b, _ in members:
        pipe.hmget(f"battery:{b}", "state", "temp_c", "bms_soh_pct")
    det = await pipe.execute() if members else []
    packs = [
        {
            "battery_id": b,
            "soc_pct": float(soc),
            "state": d[0] or "ON_SHELF",
            "temp_c": float(d[1]) if d[1] else None,
            "soh_pct": float(d[2]) if d[2] else None,
        }
        for (b, soc), d in zip(members, det, strict=True)
    ]
    cfg = SchedulerConfig.from_params(params)
    plan, rows = station_actions(packs, f["hourly"][i], int(st["n_chargers"]), now, cfg, full)
    act = {a["battery_id"]: a for a in rows}
    slots = await _slots(r, station_id, [p["battery_id"] for p in packs], int(st["n_slots"]))

    amb = Weather(params, tz.total_seconds() / 3600).ambient_c(now) + st["shelf_temp_offset_c"]
    thr = float(params("ledger.reference.cooldown_threshold_c"))
    tau_h = float(params("ledger.reference.cooling_tau_h"))
    svc_soh, svc_t = float(params("views.service_soh_pct")), float(params("views.service_temp_c"))
    hot_c = float(params("views.shelf_alert_c"))

    out_slots = []
    for p in packs:
        a = act[p["battery_id"]]
        t, soh = p["temp_c"], p["soh_pct"]
        charging = p["state"] == "CHARGING"
        if (soh is not None and soh < svc_soh) or (t is not None and t >= svc_t):
            status = "PULL_FOR_SERVICE"
            why = f"SoH {soh:.0f} % < {svc_soh:.0f} %" if soh and soh < svc_soh else f"{t:.0f} °C"
            nxt = {"action": "PULL", "at": None, "reason": f"pull for service: {why}"}
        elif charging:
            status = "CHARGING_ON_PLAN"
            nxt = {"action": a["action"], "at": a["at"], "reason": f"charging: {a['reason']}"}
        elif p["soc_pct"] >= full:
            status, nxt = "READY", {"action": "HAND_OUT", "at": None, "reason": "full"}
        elif t is not None and t > max(thr, amb) + 0.5 and a["action"] == "PLUG_IN":
            status = "COOLING"
            target = max(thr, amb + 0.5)
            wait_h = tau_h * math.log(max((t - amb) / max(target - amb, 1e-3), 1.0))
            at = max(now + timedelta(hours=wait_h), datetime.fromisoformat(a["at"]))
            nxt = {
                "action": "PLUG_IN",
                "at": at.isoformat(),
                "reason": f"cooling: {t:.0f} °C, charge after {_local(at, tz)}",
            }
        else:
            status = "HELD_ON_PLAN" if a["action"] == "HOLD" else "CHARGING_ON_PLAN"
            when = f" at {_local(datetime.fromisoformat(a['at']), tz)}" if a["at"] else ""
            nxt = {"action": a["action"], "at": a["at"], "reason": a["reason"] + when}
        out_slots.append(
            {
                "slot": slots[p["battery_id"]],
                "battery_id": p["battery_id"],
                "soc_pct": round(p["soc_pct"], 1),
                "temp_c": t,
                "soh_pct": soh,
                "status": status,
                "colour": COLOURS[status],
                "next": nxt,
                "plugged_in": charging,
            }
        )
    out_slots.sort(key=lambda s: s["slot"])

    ready = [s for s in out_slots if s["status"] == "READY"]
    if ready:
        best = min(ready, key=lambda s: (s["temp_c"] or 0.0, -s["soc_pct"]))
        handover = {
            "slot": best["slot"],
            "battery_id": best["battery_id"],
            "text": f"Hand over slot {best['slot']} ({best['soc_pct']:.0f} %)",
        }
    else:
        op = OfferParams.from_params(params)
        off = partial_offer(
            [
                {
                    "key": s["slot"],
                    "soc": s["soc_pct"],
                    "state": "CHARGING" if s["plugged_in"] else "SHELF",
                }
                for s in out_slots
                if s["status"] != "PULL_FOR_SERVICE"
            ],
            op,
            cfg.hours_to_full,
        )
        if off:
            wait = f"wait {off['wait_min']:.0f} min" if off["wait_min"] else "no full pack soon"
            handover = {
                "slot": None,
                "partial_offer": off | {"coins": op.coins, "pricing": "pro-rata by energy"},
                "text": f"No full pack. Offer slot {off['key']} at {off['soc']:.0f} %, or {wait}",
            }
        else:
            handover = {
                "slot": None,
                "text": "No full pack and nothing above "
                f"{op.min_soc:.0f} %: send the driver to the next station",
            }

    fp_phi, fp_phi0 = cfg.phi, cfg.phi0
    hourly = np.asarray(f["hourly"][i][:4], float)
    arrivals = [
        {
            "from": _local(now + timedelta(hours=k), tz),
            "p50": round(float(x), 1),
            "p90": round(float(x + Z90 * math.sqrt(fp_phi * x + fp_phi0)), 1),
        }
        for k, x in enumerate(hourly)
    ]

    alerts = []
    hot = [
        s
        for s in out_slots
        if s["temp_c"] and s["temp_c"] > hot_c and s["status"] != "CHARGING_ON_PLAN"
    ]
    if hot:
        alerts.append(
            {
                "level": "warn",
                "code": "SHELF_HOT",
                "text": f"shelf above {hot_c:.0f} °C: {len(hot)} pack(s), max "
                f"{max(s['temp_c'] for s in hot):.0f} °C",
            }
        )
    if plan.need.size and plan.need[0] > plan.supply[0]:
        alerts.append(
            {
                "level": "warn",
                "code": "BUFFER_AT_RISK",
                "text": f"buffer at risk: {int(plan.supply[0])} full vs "
                f"{int(plan.need[0])} needed this hour (P90 + spare)",
            }
        )
    if plan.mode == "fallback":
        alerts.append({"level": "info", "code": "CHARGE_ALL", "text": plan.reason})
    svc = [s for s in out_slots if s["status"] == "PULL_FOR_SERVICE"]
    if svc:
        alerts.append(
            {
                "level": "warn",
                "code": "PULL_FOR_SERVICE",
                "text": f"{len(svc)} pack(s) to pull for service",
            }
        )

    care = None
    try:
        from bg.api.routes.ledger import _card, _station_table

        t = await cached("care_table", 300.0, lambda: _station_table(SimpleNamespace(app=app), 1))
        if station_id in t["ids"]:
            c = _card(t, t["ids"].index(station_id))
            care = {
                "care_score": c["care_score"],
                "bonus_rupees_so_far": c["bonus_rupees"],
                "period": "last ledger day",
            }
    except HTTPException:
        care = None  # ledger empty

    return {
        "station_id": station_id,
        "at": now.isoformat(),
        "local_time": _local(now, tz),
        "open": bool(f["open_h"][i] <= f["local_h"] < f["close_h"][i]),
        "plan_mode": plan.mode,
        "slots": out_slots,
        "counts": {k: sum(1 for s in out_slots if s["status"] == k) for k in COLOURS},
        "hand_over": handover,
        "arrivals_next_4h": arrivals,
        "care_today": care,
        "alerts": alerts,
        "legend": COLOURS,
    }


@router.get("/stations/{station_id}", summary="Shop view for one station")
async def get_shop_view(station_id: str, request: Request) -> dict[str, Any]:
    """Shelf slots (colour-coded), next action per pack with a plain-language reason,
    the slot to hand over next (or a partial-pack offer), expected arrivals for 4 h
    (P50/P90), today's care score and bonus, and alerts."""
    return await shop_view(request.app, station_id)
