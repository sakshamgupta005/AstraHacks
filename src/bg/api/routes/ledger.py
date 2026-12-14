"""Damage ledger and fair-referee scores.

Periods end at the latest ledger window (fast-forward data lives in the past), and cover
the last `days` days. Scores compare like with like inside that period: drivers within
segment x ambient band x pack-SoH band, shops within their zone.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request

from bg.common.config import load_params
from bg.ledger.attribution import FIXES, REASONS
from bg.ledger.scores import ScoreParams, score_drivers, score_shops, zone_reference_median

router = APIRouter(tags=["ledger"])
_SP: ScoreParams | None = None
MIN_SWAPS_FOR_RANKING = 10


def sp() -> ScoreParams:
    global _SP
    if _SP is None:
        _SP = ScoreParams.from_params(load_params())
    return _SP


async def _period(request: Request, days: int) -> tuple[datetime, datetime]:
    end = await request.app.state.pg.fetchval(
        "SELECT max(interval_end) FROM wear_ledger "
        "WHERE interval_start > (SELECT max(interval_start) FROM wear_ledger) - interval '1 day'"
    )
    if end is None:
        raise HTTPException(404, "the ledger is empty (run the ledger worker)")
    return end - timedelta(days=days), end


async def _fleet_daily_fade(request: Request, start: datetime, end: datetime) -> float:
    row = await request.app.state.pg.fetchrow(
        "SELECT sum(wear_pct) AS w, count(DISTINCT battery_id) AS n FROM ledger_daily_battery "
        "WHERE day >= $1 AND day < $2",
        start,
        end,
    )
    days = max((end - start).total_seconds() / 86400.0, 1e-9)
    return float(row["w"] or 0.0) / max(int(row["n"] or 0), 1) / days


def _reason_lines(by_reason: dict[str, float]) -> list[str]:
    tot = sum(by_reason.values())
    if tot <= 0:
        return []
    out = []
    for rc, v in sorted(by_reason.items(), key=lambda kv: -kv[1])[:3]:
        if v > 0:
            out.append(f"{rc}: {v / tot:.0%} of avoidable wear — {FIXES[rc]}")
    return out


# ---------------------------------------------------------------------------- ledger


@router.get("/ledger/batteries/{battery_id}")
async def battery_story(
    battery_id: str, request: Request, days: int = Query(30, ge=1, le=365)
) -> dict[str, Any]:
    """A pack's life story: wear by bucket, owner and reason code, in SoH points, INR and
    days of life."""
    pg = request.app.state.pg
    start, end = await _period(request, days)
    rows = await pg.fetch(
        "SELECT bucket, owner_type, reason_code, sum(wear_pct) AS w, sum(rupees) AS rs "
        "FROM ledger_daily_battery WHERE battery_id = $1 AND day >= $2 AND day < $3 "
        "GROUP BY 1, 2, 3",
        battery_id,
        start,
        end,
    )
    if not rows and not await pg.fetchval(
        "SELECT 1 FROM batteries WHERE battery_id = $1", battery_id
    ):
        raise HTTPException(404, f"battery {battery_id} not found")
    owners = await pg.fetch(
        "SELECT owner_type, owner_id, reason_code, sum(avoidable_pct) AS w, sum(rupees) AS rs "
        "FROM wear_ledger WHERE battery_id = $1 AND interval_start >= $2 AND interval_start < $3 "
        "AND owner_type <> 'environment' GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 10",
        battery_id,
        start,
        end,
    )
    daily = await _fleet_daily_fade(request, start, end)
    total = sum(r["w"] for r in rows)

    def group(col: str) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for r in rows:
            g = out.setdefault(r[col], {"wear_pct": 0.0, "rupees": 0.0})
            g["wear_pct"] += r["w"]
            g["rupees"] += r["rs"]
        for g in out.values():
            g["days_of_life"] = g["wear_pct"] / daily if daily else None
            g["wear_pct"] = round(g["wear_pct"], 6)
            g["rupees"] = round(g["rupees"], 2)
            g["days_of_life"] = round(g["days_of_life"], 3) if daily else None
        return out

    by_reason = {r["reason_code"]: 0.0 for r in rows if r["reason_code"] in REASONS}
    for r in rows:
        if r["reason_code"] in REASONS:
            by_reason[r["reason_code"]] += r["w"]
    return {
        "battery_id": battery_id,
        "period": {"start": start, "end": end, "days": days},
        "total": {
            "wear_pct": round(total, 6),
            "rupees": round(float(sp().rupees(total)), 2),
            "days_of_life": round(total / daily, 3) if daily else None,
        },
        "by_bucket": group("bucket"),
        "by_owner": group("owner_type"),
        "by_reason": group("reason_code"),
        "explain": _reason_lines(by_reason),
        "top_owners": [
            {
                "owner_type": o["owner_type"],
                "owner_id": o["owner_id"],
                "reason_code": o["reason_code"],
                "wear_pct": round(o["w"], 6),
                "rupees": round(o["rs"], 2),
            }
            for o in owners
        ],
        "fleet_avg_daily_fade_pct": daily,
    }


@router.get("/ledger/summary")
async def ledger_summary(request: Request, days: int = Query(7, ge=1, le=365)) -> dict[str, Any]:
    """Fleet wear split by bucket and by owner, with INR and days of life."""
    pg = request.app.state.pg
    start, end = await _period(request, days)
    rows = await pg.fetch(
        "SELECT bucket, owner_type, reason_code, sum(wear_pct) AS w, sum(rupees) AS rs "
        "FROM ledger_daily_battery WHERE day >= $1 AND day < $2 GROUP BY 1, 2, 3",
        start,
        end,
    )
    n = await pg.fetchval(
        "SELECT count(DISTINCT battery_id) FROM ledger_daily_battery WHERE day >= $1 AND day < $2",
        start,
        end,
    )
    total = sum(r["w"] for r in rows) or 1e-12
    span = (end - start).total_seconds() / 86400.0
    daily = total / max(n or 0, 1) / span

    def split(col: str) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for r in rows:
            g = out.setdefault(r[col], {"wear_pct": 0.0, "rupees": 0.0})
            g["wear_pct"] += r["w"]
            g["rupees"] += r["rs"]
        return {
            k: {
                "share": round(v["wear_pct"] / total, 4),
                "wear_pct": round(v["wear_pct"], 4),
                "rupees": round(v["rupees"], 0),
                "days_of_life_per_pack": round(v["wear_pct"] / max(n or 0, 1) / daily, 3),
            }
            for k, v in out.items()
        }

    return {
        "period": {"start": start, "end": end, "days": days},
        "batteries": n,
        "total_wear_pct": round(total, 4),
        "total_rupees": round(sum(r["rs"] for r in rows), 0),
        "fleet_avg_daily_fade_pct_per_pack": daily,
        "by_bucket": split("bucket"),
        "by_owner": split("owner_type"),
        "by_reason": split("reason_code"),
    }


# ---------------------------------------------------------------------------- drivers


@router.get("/scores/drivers/{driver_id}")
async def driver_score(
    driver_id: str, request: Request, days: int = Query(7, ge=1, le=60)
) -> dict[str, Any]:
    """Gentle km, coins and how this driver compares with drivers in the same conditions."""
    start, end = await _period(request, days)
    rows = await request.app.state.pg.fetch(
        "SELECT l.driver_id, d.segment, sum(l.km) AS km, sum(l.wear_pct) AS road, "
        "sum(l.avoidable_pct) AS avoid, sum(l.ambient_x_km) AS amb, sum(l.soh_x_km) AS soh, "
        "sum(l.avoidable_pct) FILTER (WHERE l.reason_code = 'DEEP_DISCHARGE') AS deep, "
        "sum(l.avoidable_pct) FILTER (WHERE l.reason_code = 'OVERLOAD') AS over "
        "FROM ledger_daily_driver l JOIN drivers d USING (driver_id) "
        "WHERE l.day >= $1 AND l.day < $2 GROUP BY 1, 2 HAVING sum(l.km) > 0",
        start,
        end,
    )
    ids = [r["driver_id"] for r in rows]
    if driver_id not in ids:
        exists = await request.app.state.pg.fetchval(
            "SELECT 1 FROM drivers WHERE driver_id = $1", driver_id
        )
        raise HTTPException(
            404, f"driver {driver_id} " + ("has no km in period" if exists else "not found")
        )
    km = np.array([r["km"] for r in rows])
    seg = np.array([0 if r["segment"] == "E_RICKSHAW" else 1 for r in rows])
    ds = score_drivers(
        km,
        np.array([r["avoid"] for r in rows]),
        np.array([r["road"] for r in rows]),
        seg,
        np.zeros(len(rows), dtype=int),
        np.array([r["amb"] for r in rows]) / km,
        np.array([r["soh"] for r in rows]) / km,
        sp(),
    )
    i = ids.index(driver_id)
    r = rows[i]
    better = float((ds.ratio > ds.ratio[i]).mean())
    return {
        "driver_id": driver_id,
        "segment": r["segment"],
        "period": {"start": start, "end": end, "days": days},
        "km": round(float(km[i]), 1),
        "gentle_km": round(float(ds.gentle_km[i]), 1),
        "coins": round(float(ds.coins[i]), 2),
        "coin_cost_rupees": round(float(ds.coin_rupees[i]), 2),
        "avoidable_wear_pct": float(r["avoid"]),
        "avoidable_wear_rupees": round(float(sp().rupees(r["avoid"])), 2),
        "wear_saved_vs_peers_rupees": round(float(ds.saved_rupees[i]), 2),
        "by_reason_pct": {"DEEP_DISCHARGE": r["deep"] or 0.0, "OVERLOAD": r["over"] or 0.0},
        "referee": {
            "avoidable_per_km": float(ds.rate[i]),
            "peer_median_per_km": float(ds.peer_median[i]),
            "ratio_to_peers": round(float(ds.ratio[i]), 3),
            "gentler_than_share_of_drivers": round(better, 3),
            "peer_group": "segment x ambient band x pack-SoH band (coarsened if < "
            f"{sp().min_group} drivers)",
        },
        "explain": _reason_lines(
            {"DEEP_DISCHARGE": r["deep"] or 0.0, "OVERLOAD": r["over"] or 0.0}
        ),
    }


# ---------------------------------------------------------------------------- stations


async def _shop_rows(pg, stations, start: datetime, end: datetime):
    """Reasons (stations x REASONS) and swap counts over [start, end)."""
    idx = {r["station_id"]: i for i, r in enumerate(stations)}
    n = len(stations)
    led = await pg.fetch(
        "SELECT station_id, owner_type, reason_code, sum(avoidable_pct) AS a "
        "FROM ledger_daily_station WHERE day >= $1 AND day < $2 AND owner_type <> 'environment' "
        "GROUP BY 1, 2, 3",
        start,
        end,
    )
    swaps = await pg.fetch(
        "SELECT station_id, count(*) AS n FROM swaps WHERE ts >= $1 AND ts < $2 GROUP BY 1",
        start,
        end,
    )
    reasons = np.zeros((n, len(REASONS)))
    for row in led:
        i = idx.get(row["station_id"])
        if i is not None and row["reason_code"] in REASONS:
            reasons[i, REASONS.index(row["reason_code"])] += row["a"]
    sw = np.zeros(n)
    for row in swaps:
        if row["station_id"] in idx:
            sw[idx[row["station_id"]]] = row["n"]
    shop = reasons[:, [REASONS.index("HOT_CHARGE"), REASONS.index("HOT_SHELF")]].sum(1)
    return reasons, sw, shop


async def _care_reference(pg, stations, zone, end: datetime) -> tuple[dict, dict]:
    """Frozen per-zone reference median: the first `care_reference_days` of the current
    calibration period (anchor + k x care_recalibrate_days), or of the data if it starts
    later. Returns (reference, window)."""
    s = sp()
    anchor = datetime.fromisoformat(str(load_params()("scores.care_calibration_anchor")))
    anchor = anchor.replace(tzinfo=end.tzinfo)
    k = int((end - anchor) / timedelta(days=s.care_recalibrate_days))
    p0 = anchor + k * timedelta(days=s.care_recalibrate_days)
    first = await pg.fetchval("SELECT min(day) FROM ledger_daily_station WHERE day >= $1", p0)
    r0 = max(p0, first) if first is not None else p0
    r1 = r0 + timedelta(days=s.care_reference_days)
    _, sw, shop = await _shop_rows(pg, stations, r0, r1)
    m = sw > 0
    ref = zone_reference_median(shop[m] / sw[m], zone[m]) if m.any() else {}
    return ref, {"start": r0, "end": r1}


async def _station_table(request: Request, days: int) -> dict[str, Any]:
    pg = request.app.state.pg
    start, end = await _period(request, days)
    stations = await pg.fetch("SELECT station_id, zone FROM stations")
    ids = [s["station_id"] for s in stations]
    zones = sorted({s["zone"] for s in stations})
    zone = np.array([zones.index(s["zone"]) for s in stations])
    n = len(ids)
    reasons, sw, shop = await _shop_rows(pg, stations, start, end)
    ref, ref_window = await _care_reference(pg, stations, zone, end)
    active = sw > 0
    ss = score_shops(
        shop[active], sw[active], zone[active], np.zeros(int(active.sum())), sp(), reference=ref
    )
    care = np.full(n, np.nan)
    bonus = np.zeros(n)
    ratio = np.full(n, np.nan)
    care[active], bonus[active], ratio[active] = ss.care, ss.bonus_rupees, ss.ratio
    return {
        "start": start,
        "end": end,
        "ids": ids,
        "zone_names": [stations[i]["zone"] for i in range(n)],
        "reasons": reasons,
        "swaps": sw,
        "shop": shop,
        "care": care,
        "bonus": bonus,
        "ratio": ratio,
        "care_reference_window": ref_window,
    }


def _card(t: dict[str, Any], i: int) -> dict[str, Any]:
    sw = max(t["swaps"][i], 1)
    by_reason = {rc: float(t["reasons"][i, k]) for k, rc in enumerate(REASONS)}
    s = sp()
    return {
        "station_id": t["ids"][i],
        "zone": t["zone_names"][i],
        "swaps": int(t["swaps"][i]),
        "avoidable_rupees_per_swap": round(float(s.rupees(t["reasons"][i].sum())) / sw, 3),
        "shop_avoidable_rupees_per_swap": round(float(s.rupees(t["shop"][i])) / sw, 3),
        "care_score": None if np.isnan(t["care"][i]) else round(float(t["care"][i]), 3),
        "bonus_rupees": round(float(t["bonus"][i]), 2),
        "top_reasons": _reason_lines(by_reason),
    }


@router.get("/scores/stations/{station_id}")
async def station_score(
    station_id: str, request: Request, days: int = Query(7, ge=1, le=60)
) -> dict[str, Any]:
    t = await _station_table(request, days)
    if station_id not in t["ids"]:
        raise HTTPException(404, f"station {station_id} not found")
    i = t["ids"].index(station_id)
    out = _card(t, i)
    out["period"] = {"start": t["start"], "end": t["end"], "days": days}
    out["referee"] = {
        "ratio_to_reference_median": (
            None if np.isnan(t["ratio"][i]) else round(float(t["ratio"][i]), 3)
        ),
        "care_formula": (
            "care = clip(1 - 0.5 x shop-caused avoidable wear per swap / zone reference "
            "median, 0, 1); the reference median is frozen from a baseline period and "
            "recalibrated quarterly"
        ),
        "reference_window": t["care_reference_window"],
    }
    out["by_reason_pct"] = {rc: float(t["reasons"][i, k]) for k, rc in enumerate(REASONS)}
    return out


@router.get("/stations/leaderboard")
async def leaderboard(
    request: Request,
    zone: str | None = None,
    days: int = Query(7, ge=1, le=60),
) -> dict[str, Any]:
    """Stations ranked by INR of avoidable wear per swap (worst first), with top reasons."""
    t = await _station_table(request, days)
    idx = [
        i
        for i in range(len(t["ids"]))
        if t["swaps"][i] >= MIN_SWAPS_FOR_RANKING and (zone is None or t["zone_names"][i] == zone)
    ]
    idx.sort(key=lambda i: -t["reasons"][i].sum() / t["swaps"][i])
    return {
        "period": {"start": t["start"], "end": t["end"], "days": days},
        "zone": zone,
        "stations": [_card(t, i) | {"rank": r + 1} for r, i in enumerate(idx)],
    }


@router.get("/rm/visit-list")
async def rm_visit_list(
    request: Request,
    zone: str | None = None,
    n: int = Query(5, ge=1, le=50),
    days: int = Query(7, ge=1, le=60),
) -> dict[str, Any]:
    """Top-n stations per zone by shop-caused avoidable INR per swap (what an RM can fix)."""
    t = await _station_table(request, days)
    zones = sorted(set(t["zone_names"])) if zone is None else [zone]
    out = {}
    for z in zones:
        idx = [
            i
            for i in range(len(t["ids"]))
            if t["zone_names"][i] == z and t["swaps"][i] >= MIN_SWAPS_FOR_RANKING
        ]
        idx.sort(key=lambda i: -t["shop"][i] / t["swaps"][i])
        out[z] = [_card(t, i) for i in idx[:n]]
    return {"period": {"start": t["start"], "end": t["end"], "days": days}, "zones": out}
