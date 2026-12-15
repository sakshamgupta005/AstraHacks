"""Live map feed (drill-down), live stats, sim clock control and data-source switching.

WebSocket `/v1/live/ws?api_key=...`: send `{"level": "city"|"district"|"station",
"bbox": [lon_min, lat_min, lon_max, lat_max], "zoom": z, "district": "SZ05",
"station_id": "STN0012"}`; re-send on pan/zoom. The server pushes a frame for the current
subscription every `interval` s (default 1.5). Every battery is always simulated; only what
is in view is sent:
- city: per-district aggregates + station positions, no battery points;
- district: battery points in the district and viewport (vehicle packs at their position,
  shelf packs at their station), capped at `cap` (default 5,000) with a spatially uniform
  sample (`sampled: true`, `total`);
- station: the full shop view.
District points are sent compact (Day 4 review, < 100 KB per update): columns, not rows;
lon/lat as integers in 1e-4 degree (~11 m) steps from the frame's bbox corner; soc and temp
rounded to whole numbers; state 0 vehicle / 1 at station. After the first (`full: true`)
frame on a subscription only changed or new points are sent, plus `removed` ids; a full
frame follows every `FULL_EVERY` frames. Send `"format": "rows"` for the old row list.
Frames go out through permessage-deflate when the client offers it (browsers do).
Every frame carries fleet totals and `data_mode` ("simulated" | "replay" | "external").
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from typing import Any

import numpy as np
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from bg.api.auth import check_scope, principal_for, require
from bg.api.v1.common import cached
from bg.common.config import load_params
from bg.forecast.service import fleet_forecast
from bg.geo.districts import load as load_districts
from bg.sources import ACTIVE_KEY, active, data_mode, registry

router = APIRouter(prefix="/v1", tags=["v1: live"])
CAP = 5000


# ------------------------------------------------------------------ stats, clock, sources


async def live_stats(app) -> dict[str, Any]:
    r = app.state.redis
    msgs = 0.0
    async for k in r.scan_iter(match="ingest:stats:*", count=100):
        h = await r.hgetall(k)
        if h.get("stream") in ("telemetry", "telemetry.v1"):
            msgs += float(h.get("msgs_per_s", 0))
    lag = []
    async for k in r.scan_iter(match="ledger:stats:*", count=100):
        v = await r.hget(k, "lag_s")
        if v is not None and float(v) >= 0:
            lag.append(float(v))
    sch = await r.hgetall("scheduler:stats")
    st = await stations(app)
    D = load_districts()
    pipe = r.pipeline(transaction=False)
    for name in D.names:
        pipe.scard(f"district:{name}:batteries")
    for s in st["ids"]:
        pipe.zcard(f"station:{s}:shelf")
    counts = await pipe.execute()
    clk = await r.hgetall("sim:clock")
    srcs = await active(r)
    return {
        "batteries_live": int(sum(counts)),
        "msgs_per_s": round(msgs, 1),
        "ledger_lag_s": max(lag) if lag else None,
        "plans_per_min": int(sch.get("plans_per_min", 0)) if sch else 0,
        "sim": {k: clk.get(k) for k in ("sim_ts", "speed", "paused", "achieved_speed")},
        "data_mode": data_mode(srcs),
        "sources_active": sorted(srcs),
    }


@router.get("/stats/live", summary="On-screen counters", dependencies=[require("shop", "driver")])
async def get_live_stats(request: Request) -> dict[str, Any]:
    """messages/s into ingest, batteries live (on vehicles + on shelves), ledger lag (s of
    telemetry not yet in the wear ledger), scheduler plans per minute, sim clock."""
    return await cached("live_stats", 1.0, lambda: live_stats(request.app))


class ClockIn(BaseModel):
    speed: float | None = Field(None, gt=0, le=3600, description="1, 60, 600 ...")
    paused: bool | None = None


@router.get("/sim/clock", summary="Simulation clock", dependencies=[require("shop", "driver")])
async def get_clock(request: Request) -> dict[str, Any]:
    return await request.app.state.redis.hgetall("sim:clock")


@router.post("/sim/clock", summary="Set sim speed / pause", dependencies=[require("company")])
async def set_clock(body: ClockIn, request: Request) -> dict[str, Any]:
    """Speed is sim-seconds per wall second. Telemetry stays at 30 s sim time; if the
    machine can't keep up, `achieved_speed` (reported by the sim) is lower than `speed`."""
    r = request.app.state.redis
    m: dict[str, Any] = {}
    if body.speed is not None:
        m["speed"] = body.speed
    if body.paused is not None:
        m["paused"] = int(body.paused)
    if m:
        await r.hset("sim:clock", mapping=m)
    return await r.hgetall("sim:clock")


class SourceIn(BaseModel):
    active: bool


@router.get(
    "/sources", summary="Data sources and which are active", dependencies=[require("company")]
)
async def get_sources(request: Request) -> dict[str, Any]:
    r = request.app.state.redis
    on = await active(r)
    out = []
    for name, s in registry().items():
        stats = await r.hgetall(f"sources:stats:{name}")
        out.append(
            {
                "name": name,
                "kind": s["kind"],
                "data_mode": s["data_mode"],
                "active": name in on,
                "stats": stats or None,
                "topic": s.get("topic"),
                "path": s.get("path"),
            }
        )
    return {"data_mode": data_mode(on), "sources": out}


@router.post(
    "/sources/{name}",
    summary="Switch a source on or off (no restart)",
    dependencies=[require("company")],
)
async def set_source(name: str, body: SourceIn, request: Request) -> dict[str, Any]:
    if name not in registry():
        raise HTTPException(404, f"unknown source {name} (config/source_mapping.yaml)")
    r = request.app.state.redis
    await active(r)  # initialise defaults first
    await (r.sadd if body.active else r.srem)(ACTIVE_KEY, name)
    return await get_sources(request)


# ------------------------------------------------------------------ map frames


async def stations(app) -> dict[str, Any]:
    async def load():
        rows = await app.state.pg.fetch(
            "SELECT station_id, lat, lon, zone FROM stations ORDER BY station_id"
        )
        lat = np.array([x["lat"] for x in rows])
        lon = np.array([x["lon"] for x in rows])
        d = load_districts().lookup(lat, lon) if rows else np.array([], int)
        return {"ids": [x["station_id"] for x in rows], "lat": lat, "lon": lon, "district": d}

    return await cached("stations", 300, load)


async def totals(app) -> dict[str, Any]:
    async def load():
        s = await live_stats(app)
        from bg.api.v1.company import savings_inputs

        inp = savings_inputs()
        from bg.ledger.scores import ScoreParams

        sp = ScoreParams.from_params(load_params())  # the one pack-cost parameter
        saved = float(sp.rupees(inp["ledger_fade_pct_baseline"] - inp["ledger_fade_pct_scheduler"]))
        per_pack_day = saved / (inp["model_packs"] * inp["model_days"])
        clk_ts = s["sim"].get("sim_ts")
        frac = 0.0
        if clk_ts:
            h = (int(clk_ts[11:13]) + int(clk_ts[14:16]) / 60 + 5.5) % 24
            frac = h / 24
        s["wear_avoided_rupees_today_est"] = round(per_pack_day * s["batteries_live"] * frac)
        s["wear_avoided_note"] = "estimate: ledger saving per pack-day (docs/savings.md) x packs"
        return s

    return await cached("totals", 1.0, load)


async def city_frame(app) -> dict[str, Any]:
    r = app.state.redis
    D = load_districts()
    st = await stations(app)
    full = float(load_params()("charging.full_soc_pct"))
    f = await cached("forecast", 60, lambda: fleet_forecast(app.state.pg, 1.0))
    pipe = r.pipeline(transaction=False)
    for s in st["ids"]:
        pipe.zcount(f"station:{s}:shelf", full, "+inf")
    for name in D.names:
        pipe.scard(f"district:{name}:batteries")
    for s in st["ids"]:
        pipe.get(f"plan:{s}")
    res = await pipe.execute()
    n = len(st["ids"])
    ready = np.array(res[:n], dtype=float)
    vehicles = res[n : n + len(D.names)]
    plans = res[n + len(D.names) :]
    alert = np.array([bool(p) and json.loads(p)["mode"] == "fallback" for p in plans], dtype=bool)
    p90 = np.zeros(n)
    if f.get("now") is not None:
        idx = f["idx"]
        p90 = np.array([float(f["p90"][idx[s]]) if s in idx else 0.0 for s in st["ids"]])
    tot = await totals(app)
    dists = []
    for k, name in enumerate(D.names):
        m = st["district"] == k
        b = D.bboxes[k]
        dists.append(
            {
                "name": name,
                "label": D.labels[k],
                "centroid": [round((b[0] + b[2]) / 2, 5), round((b[1] + b[3]) / 2, 5)],
                "vehicles": int(vehicles[k]),
                "stations": int(m.sum()),
                "ready_packs": int(ready[m].sum()),
                "p90_demand_next_h": round(float(p90[m].sum()), 1),
                "alerts": int(alert[m].sum()),
                "wear_avoided_rupees_today_est": round(
                    tot["wear_avoided_rupees_today_est"] * int(vehicles[k]) / max(sum(vehicles), 1)
                ),
            }
        )
    return {
        "districts": dists,
        "districts_source": D.source,
        "stations": [
            {
                "id": s,
                "lat": round(float(st["lat"][i]), 5),
                "lon": round(float(st["lon"][i]), 5),
                "district": D.names[st["district"][i]] if st["district"][i] >= 0 else None,
                "ready": int(ready[i]),
                "alert": bool(alert[i]),
            }
            for i, s in enumerate(st["ids"])
        ],
    }


def uniform_sample(lon: np.ndarray, lat: np.ndarray, cap: int, bbox) -> np.ndarray:
    """Spatially uniform sample: bin into a grid, take points round-robin across cells."""
    if lon.size <= cap:
        return np.arange(lon.size)
    g = 32
    cx = np.clip(((lon - bbox[0]) / max(bbox[2] - bbox[0], 1e-9) * g).astype(int), 0, g - 1)
    cy = np.clip(((lat - bbox[1]) / max(bbox[3] - bbox[1], 1e-9) * g).astype(int), 0, g - 1)
    cell = cy * g + cx
    order = np.lexsort((np.random.default_rng(0).random(lon.size), cell))
    cell_sorted = cell[order]
    starts = np.r_[0, np.nonzero(np.diff(cell_sorted))[0] + 1]
    rank = np.arange(lon.size) - np.repeat(starts, np.diff(np.r_[starts, lon.size]))
    return order[np.argsort(rank, kind="stable")[:cap]]


async def district_frame(app, district: str, bbox, cap: int, fmt: str = "") -> dict[str, Any]:
    r = app.state.redis
    D = load_districts()
    if district not in D.names:
        return {"error": f"unknown district {district}"}
    k = D.names.index(district)
    bbox = bbox or list(D.bboxes[k])
    ids = list(await r.smembers(f"district:{district}:batteries"))
    pipe = r.pipeline(transaction=False)
    for b in ids:
        pipe.hmget(f"battery:{b}", "lat", "lon", "soc_pct", "temp_c", "state")
    rows = await pipe.execute() if ids else []
    st = await stations(app)
    in_d = [i for i in range(len(st["ids"])) if st["district"][i] == k]
    pipe = r.pipeline(transaction=False)
    for i in in_d:
        pipe.zrange(f"station:{st['ids'][i]}:shelf", 0, -1, withscores=True)
    shelves = await pipe.execute() if in_d else []
    pts = []  # (id, lon, lat, soc, temp, state)
    for b, (la, lo, soc, t, s) in zip(ids, rows, strict=True):
        if la and lo and s == "ON_VEHICLE":
            pts.append((b, float(lo), float(la), float(soc or 0), float(t or 0), s))
    full = float(load_params()("charging.full_soc_pct"))
    st_out = []
    for i, sh in zip(in_d, shelves, strict=True):
        lo, la = float(st["lon"][i]), float(st["lat"][i])
        for b, soc in sh:
            pts.append((b, lo, la, float(soc), None, "AT_STATION"))
        st_out.append(
            {
                "id": st["ids"][i],
                "lat": round(la, 5),
                "lon": round(lo, 5),
                "ready": sum(1 for _, soc in sh if soc >= full),
                "packs": len(sh),
            }
        )
    lon = np.array([p[1] for p in pts])
    lat = np.array([p[2] for p in pts])
    inv = (
        (lon >= bbox[0]) & (lon <= bbox[2]) & (lat >= bbox[1]) & (lat <= bbox[3])
        if pts
        else np.zeros(0, bool)
    )
    idx = np.nonzero(inv)[0]
    keep = idx[uniform_sample(lon[idx], lat[idx], cap, bbox)] if idx.size else idx
    head = {
        "district": district,
        "bbox": [float(x) for x in bbox],
        "total": int(idx.size),
        "sampled": bool(idx.size > keep.size),
        "stations": st_out,
    }
    if fmt != "rows":
        q = [
            (
                pts[j][0],
                round((pts[j][1] - bbox[0]) * GRID),
                round((pts[j][2] - bbox[1]) * GRID),
                round(pts[j][3]),
                -1 if pts[j][4] is None else round(pts[j][4]),
                0 if pts[j][5] == "ON_VEHICLE" else 1,
            )
            for j in keep
        ]
        return head | {"_points": {p[0]: p[1:] for p in q}}
    return head | {
        "batteries": [
            {
                "id": pts[j][0],
                "lon": round(pts[j][1], 5),
                "lat": round(pts[j][2], 5),
                "soc": round(pts[j][3], 1),
                "temp": None if pts[j][4] is None else round(pts[j][4], 1),
                "state": pts[j][5],
            }
            for j in keep
        ],
    }


GRID = 10_000  # 1e-4 degree steps (~11 m)
FULL_EVERY = 20  # frames between full district frames on one subscription
COLS = ("lon", "lat", "soc", "temp", "state")


def encode_points(points: dict[str, tuple], prev: dict[str, tuple] | None) -> dict[str, Any]:
    """Columnar district points; a delta against `prev` if given (None = full frame)."""
    send = points if prev is None else {b: v for b, v in points.items() if prev.get(b) != v}
    cols = list(zip(*send.values(), strict=True)) if send else [()] * len(COLS)
    out: dict[str, Any] = {
        "full": prev is None,
        "grid": GRID,
        "batteries": {"id": list(send), **{c: list(v) for c, v in zip(COLS, cols, strict=True)}},
    }
    if prev is not None:
        out["removed"] = [b for b in prev if b not in points]
    return out


async def frame(app, sub: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    level = sub.get("level", "city")
    if level == "station":
        from bg.api.v1.shop import shop_view

        body = {"shop": await shop_view(app, sub["station_id"])}
    elif level == "district":
        body = await district_frame(
            app,
            sub.get("district", ""),
            sub.get("bbox"),
            int(sub.get("cap", CAP)),
            str(sub.get("format", "")),
        )
    else:
        body = await cached("city", 1.0, lambda: city_frame(app))
    tot = await totals(app)
    return {
        "type": "frame",
        "level": level,
        "data_mode": tot["data_mode"],
        "map_attribution": load_districts().attribution,
        "totals": tot,
        "build_ms": round((time.perf_counter() - t0) * 1000, 1),
        "sent_at": time.time(),
        **body,
    }


@router.websocket("/live/ws")
async def live_ws(ws: WebSocket, api_key: str = "", interval: float = 1.5) -> None:
    pr = principal_for(api_key)
    if pr is None:
        await ws.close(code=4401)
        return
    await ws.accept()
    sub: dict[str, Any] = {"level": "city"}
    interval = min(max(interval, 0.5), 5.0)
    prev: dict[str, tuple] | None = None  # district points last sent (delta base)
    n_since_full = 0

    async def reader():
        nonlocal sub, prev
        while True:
            msg = await ws.receive_json()
            if isinstance(msg, dict):
                sub, prev = msg, None  # new subscription: next frame is full

    task = asyncio.create_task(reader())
    try:
        while not task.done():
            t = time.monotonic()
            try:
                if sub.get("level") == "station":
                    if pr.role == "driver":
                        raise HTTPException(403, "station level needs a shop or company key")
                    check_scope(pr, station_id=str(sub.get("station_id")))
                f = await frame(ws.app, sub)
                pts = f.pop("_points", None)
                if pts is not None:
                    base = prev if n_since_full < FULL_EVERY else None
                    f |= encode_points(pts, base)
                    n_since_full = 0 if base is None else n_since_full + 1
                    prev = pts
                await ws.send_text(json.dumps(f, default=str, separators=(",", ":")))
            except HTTPException as e:
                await ws.send_text(json.dumps({"type": "error", "detail": e.detail}))
            except (KeyError, TypeError, ValueError, IndexError) as e:  # malformed subscription
                await ws.send_text(
                    json.dumps({"type": "error", "detail": f"bad subscription: {e!r}"})
                )
            await asyncio.sleep(max(interval - (time.monotonic() - t), 0.05))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect):
            await task
