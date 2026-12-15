"""Forecast from the database: the swap log (habit, each driver's swap SoC and usual
station) and the last minutes of telemetry (live SoC and drain of packs in vehicles).
"Now" is the latest swap in the DB, so fast-forward data works the same as live data."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import numpy as np

from bg.common.config import load_params, load_sim_config
from bg.forecast.model import (
    ForecastParams,
    combine,
    habit_expected,
    habit_rate,
    hourly_profile,
    live_expected,
)

LIVE_WINDOW_MIN = 15


def _nearest_24h(lat, lon, is24) -> np.ndarray:
    out = np.full(lat.size, -1, dtype=np.int64)
    if is24.any():
        c = np.nonzero(is24)[0]
        d = np.hypot(lat[:, None] - lat[c][None, :], lon[:, None] - lon[c][None, :])
        out = c[d.argmin(1)]
    return out


async def fleet_forecast(pg, horizon_h: float | None = None, at_local_h: float | None = None):
    """P50/P90 swaps per station in [now, now + horizon) (or, with `at_local_h`, a habit-only
    window starting at that local hour, e.g. opening). Returns a dict of arrays + context."""
    params = load_params()
    fp = ForecastParams.from_params(params)
    H = float(horizon_h or params("scheduler.horizon_h"))
    tz = timedelta(hours=float(load_sim_config()["world"]["timezone_offset_hours"]))
    now: datetime | None = await pg.fetchval("SELECT max(ts) FROM swaps")
    st = await pg.fetch(
        "SELECT station_id, lat, lon, n_chargers, open_hour_local, close_hour_local "
        "FROM stations ORDER BY station_id"
    )
    ids = [r["station_id"] for r in st]
    idx = {s: i for i, s in enumerate(ids)}
    n = len(ids)
    open_h = np.array([r["open_hour_local"] for r in st], dtype=float)
    close_h = np.array([r["close_hour_local"] for r in st], dtype=float)
    lat = np.array([r["lat"] for r in st], dtype=float)
    lon = np.array([r["lon"] for r in st], dtype=float)
    ctx: dict[str, Any] = {"ids": ids, "idx": idx, "stations": st, "now": now, "tz": tz}
    if now is None or n == 0:
        z = np.zeros(n)
        return {"p50": z, "p90": z, "habit": z, "live": z, "naive": z} | ctx | {"days": 0}

    loc_now = now + tz
    today0 = (loc_now.replace(hour=0, minute=0, second=0, microsecond=0)) - tz
    first = today0 - timedelta(days=fp.habit_days)
    rows = await pg.fetch(
        "SELECT station_id, driver_id, battery_out_id, ts, soc_in FROM swaps "
        "WHERE ts >= $1 AND ts <= $2 ORDER BY ts",
        first,
        now,
    )
    counts = np.zeros((n, fp.habit_days, 24))
    swap_soc: dict[str, float] = {}
    usual: dict[str, dict[int, int]] = {}
    holder: dict[str, str] = {}
    days_seen = set()
    for r in rows:
        s = idx.get(r["station_id"])
        if s is None:
            continue
        lt = r["ts"] + tz
        d = (r["ts"] - first).days
        if 0 <= d < fp.habit_days:
            counts[s, d, lt.hour] += 1
            days_seen.add(d)
        v = swap_soc.get(r["driver_id"])
        swap_soc[r["driver_id"]] = r["soc_in"] if v is None else 0.7 * v + 0.3 * r["soc_in"]
        u = usual.setdefault(r["driver_id"], {})
        u[s] = u.get(s, 0) + 1
        holder[r["battery_out_id"]] = r["driver_id"]
    keep = sorted(days_seen)
    counts = counts[:, keep, :] if keep else counts[:, :0, :]
    rate = habit_rate(counts, fp)
    local_h = loc_now.hour + loc_now.minute / 60
    h0 = local_h if at_local_h is None else at_local_h
    habit = habit_expected(rate, h0, H, open_h, close_h)
    naive = habit_expected(counts[:, -1, :], h0, H, open_h, close_h) if keep else np.zeros(n)
    near_h = min(H, fp.live_horizon_h)
    habit_near = habit_expected(rate, h0, near_h, open_h, close_h)

    live = np.zeros(n)
    n_veh = 0
    if at_local_h is None:
        tel = await pg.fetch(
            "SELECT battery_id, min(soc_pct) AS lo, max(soc_pct) AS hi, "
            "extract(epoch FROM max(ts) - min(ts)) AS dt, "
            "(array_agg(soc_pct ORDER BY ts DESC))[1] AS soc, "
            "(array_agg(lat ORDER BY ts DESC))[1] AS lat, "
            "(array_agg(lon ORDER BY ts DESC))[1] AS lon "
            "FROM telemetry WHERE ts > $1 AND ts <= $2 AND vehicle_id IS NOT NULL "
            "GROUP BY battery_id",
            now - timedelta(minutes=LIVE_WINDOW_MIN),
            now,
        )
        fleet_soc = float(np.median(list(swap_soc.values()))) if swap_soc else 20.0
        socs, drains, sw, stn = [], [], [], []
        for r in tel:
            if not r["dt"] or r["hi"] - r["lo"] < 0.2:
                continue  # not moving
            drv = holder.get(r["battery_id"])
            socs.append(r["soc"])
            drains.append((r["hi"] - r["lo"]) / (float(r["dt"]) / 3600))
            sw.append(swap_soc.get(drv, fleet_soc) if drv else fleet_soc)
            if drv and usual.get(drv):
                stn.append(max(usual[drv], key=usual[drv].get))
            else:
                stn.append(int(np.argmin(np.hypot(lat - (r["lat"] or 0), lon - (r["lon"] or 0)))))
        n_veh = len(socs)
        if n_veh:
            live, _ = live_expected(
                np.array(socs),
                np.array(drains),
                np.array(sw),
                np.array(stn),
                np.ones(n_veh, bool),
                near_h,
                n,
                fp,
                local_h,
                open_h,
                close_h,
                _nearest_24h(lat, lon, (open_h <= 0) & (close_h >= 24)),
            )
        p50, p90 = combine(live, habit_near, habit - habit_near, fp, H)
    else:  # habit only
        p50, p90 = combine(
            np.zeros(n), habit_near / max(fp.b_habit, 1e-9), habit - habit_near, fp, H
        )
    # Hourly P50 profile for the planner, built as FleetForecaster.hourly does: habit per
    # hour, the first hour habit + live.
    lookahead = int(params("scheduler.lookahead_h"))
    hourly = hourly_profile(rate, h0, lookahead, open_h, close_h)
    if at_local_h is None:
        h1 = habit_expected(rate, h0, 1.0, open_h, close_h)
        hourly[:, 0] = np.maximum(fp.b_live * live + fp.b_habit * h1, 0.0) if near_h >= 1.0 else h1
    # Driver intents (loyalty loop): each open intent adds its driver's reliability to the
    # declared station in its hour. (The live signal is not de-duplicated against intents
    # here; the simulator's forecaster does that, the DB path keeps it simple.)
    n_int = 0
    w_int = float(load_params()("loyalty.intent_forecast_weight"))  # 0 = intents off
    if at_local_h is None and w_int > 0:
        from asyncpg.exceptions import UndefinedTableError

        from bg.loyalty.service import forecast_intents

        try:
            ints = await forecast_intents(pg, now, max(H, float(lookahead)))
        except UndefinedTableError:  # migration 006 not applied: forecast without intents
            ints = []
        for sid, h, w in ints:
            s = idx.get(sid)
            if s is None:
                continue
            n_int += 1
            w *= w_int
            if h < lookahead:
                hourly[s, int(h)] += w
            if h < H:
                p50[s] += w
                p90[s] += w
    return {
        "intents_used": n_int,
        "hourly": hourly,
        "p50": p50,
        "p90": p90,
        "habit": habit,
        "live": live,
        "naive": naive,
        "days": len(keep),
        "vehicles_moving": n_veh,
        "horizon_h": H,
        "local_h": local_h,
        "open_h": open_h,
        "close_h": close_h,
    } | ctx
