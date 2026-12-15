"""Twin demo playback: today's charging vs Guardian, from a recording (bg.demo.record).

Reads only files under demo/ (no database, no Redis), so it works offline.
- `GET /v1/demo/frame?mode=loop`: wall-clock loop, `loop_seconds_per_day` per day
  (demo/schedule.yaml); day 3 wraps to day 1.
- `GET /v1/demo/frame?day=N&mode=explore&t=HH:MM`: any moment of a day.
- `GET /v1/demo/frame?day=N&mode=director`: the current director step of that day
  (demo/director_dayN.yaml); `POST /v1/demo/next|prev|reset` move it. Callouts name
  metrics ({guardian.stranded}, {baseline.rupees_lost}, {delta.packs_full}) and are filled
  from the frame.
- `GET /v1/demo/days`: per-day counters per side, cumulative and day-over-day.
- `GET /v1/demo/learning?station=`: what the forecaster learnt for one station in the warm-up.
- `GET /v1/demo/warmup-story`: learning curve, week 1/2, day 2 vs day 14, hand-off line.
- `GET /v1/drivers/{driver_id}/notifications`: the closure notifications a driver got.
"""

from __future__ import annotations

import gzip
import json
import re
import time
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException, Query

from bg.api.auth import require
from bg.common.config import project_root

router = APIRouter(prefix="/v1/demo", tags=["v1: twin demo"])
notif_router = APIRouter(prefix="/v1/drivers", tags=["v1: twin demo"])
PLAYED = ("baseline", "guardian")
_director = {"day": 1, "step": 0}
_loop_epoch = time.time()


def _demo_dir() -> Path:
    return project_root() / "demo"


@cache
def schedule() -> dict[str, Any]:
    return yaml.safe_load((_demo_dir() / "schedule.yaml").read_text(encoding="utf-8"))


@cache
def recording(name: str | None = None) -> dict[str, Any]:
    names = [name] if name else [schedule()["recording"], "mini"]
    for n in names:
        d = _demo_dir() / "recordings" / n
        if (d / "meta.json").exists():
            rec = {"name": n, "meta": json.loads((d / "meta.json").read_text(encoding="utf-8"))}
            for side in ("baseline", "guardian", "guardian_no_notify"):
                p = d / f"{side}.json.gz"
                if p.exists():
                    with gzip.open(p, "rt", encoding="utf-8") as f:
                        rec[side] = json.load(f)
            return rec
    raise HTTPException(404, "no demo recording: run `make demo-record` (or the mini one)")


def _n_days() -> int:
    return len(recording()["guardian"]["days"])


def _frame_at(day: int, idx: int) -> dict[str, Any]:
    rec = recording()
    if not 1 <= day <= _n_days():
        raise HTTPException(404, f"day must be 1..{_n_days()}")
    sides = {s: rec[s]["days"][day - 1]["frames"] for s in PLAYED}
    n = min(len(f) for f in sides.values())
    idx = max(0, min(idx, n - 1))
    c = {s: sides[s][idx]["c"] for s in PLAYED}
    delta = {k: round(c["baseline"][k] - c["guardian"][k], 1) for k in c["guardian"]}
    return {
        "day": day,
        "date": rec["guardian"]["days"][day - 1]["date"],
        "t": sides["guardian"][idx]["t"],
        "frame": idx,
        "frames_in_day": n,
        "counters": c | {"delta": delta},
        "stations": {s: sides[s][idx]["s"] for s in PLAYED},
        "closure": rec["meta"]["closure"],
    }


def _index_of(day: int, t: str) -> int:
    frames = recording()["guardian"]["days"][day - 1]["frames"]
    for i, f in enumerate(frames):
        if f["t"] >= t:
            return i
    return len(frames) - 1


@cache
def director(day: int) -> list[dict[str, Any]]:
    p = _demo_dir() / f"director_day{day}.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8"))["steps"] if p.exists() else []


_FIELD = re.compile(r"\{(baseline|guardian|delta)\.([a-z_]+)\}")


def render(text: str, counters: dict[str, dict[str, float]]) -> str:
    def val(m: re.Match) -> str:
        v = counters[m.group(1)][m.group(2)]
        return f"{v:,.0f}" if abs(v) >= 100 else f"{v:g}"

    return _FIELD.sub(val, text)


@router.get("/meta", summary="What was recorded: size, seed, warm-up, closure")
async def meta() -> dict[str, Any]:
    rec = recording()
    return {
        "recording": rec["name"],
        **rec["meta"],
        "days": _n_days(),
        "stations": rec["guardian"]["stations"],
    }


@router.get("/frame", summary="One playback frame (loop | explore | director)")
async def frame(
    mode: str = Query("loop", pattern="^(loop|explore|director)$"),
    day: int = 1,
    t: str = Query("08:00", pattern=r"^\d\d:\d\d$"),
) -> dict[str, Any]:
    if mode == "loop":
        per_day = float(schedule()["loop_seconds_per_day"])
        pos = (time.time() - _loop_epoch) % (per_day * _n_days())
        day = int(pos // per_day) + 1
        n = len(recording()["guardian"]["days"][day - 1]["frames"])
        return {"mode": mode} | _frame_at(day, int((pos % per_day) / per_day * n))
    if mode == "explore":
        return {"mode": mode} | _frame_at(day, _index_of(day, t))
    if _director["day"] != day:
        _director.update(day=day, step=0)
    steps = director(day)
    if not steps:
        raise HTTPException(404, f"no director script for day {day}")
    st = steps[_director["step"]]
    f = _frame_at(day, _index_of(day, st["at"]))
    return {
        "mode": mode,
        "step": _director["step"] + 1,
        "steps": len(steps),
        "callout": render(st["callout"], f["counters"]),
        "metrics": st.get("metrics", []),
    } | f


def _move(by: int | None) -> dict[str, Any]:
    n = len(director(_director["day"]))
    _director["step"] = 0 if by is None else max(0, min(_director["step"] + by, n - 1))
    return dict(_director)


@router.post("/next", summary="Director: next step")
async def next_step() -> dict[str, Any]:
    return _move(1)


@router.post("/prev", summary="Director: previous step")
async def prev_step() -> dict[str, Any]:
    return _move(-1)


@router.post("/reset", summary="Director: back to step 1")
async def reset() -> dict[str, Any]:
    return _move(None)


def day_table() -> dict[str, Any]:
    rec = recording()
    out: dict[str, Any] = {}
    for s in ("baseline", "guardian", "guardian_no_notify"):
        if s not in rec:
            continue
        ends = [d["end"] for d in rec[s]["days"]]
        rows = []
        for i, e in enumerate(ends):
            prev = ends[i - 1] if i else {k: 0 for k in e}
            # packs_full is a level (not a running total): the day's value is the level at
            # the end of the day either way
            day = {k: (e[k] if k == "packs_full" else round(e[k] - prev[k], 1)) for k in e}
            rows.append({"day": i + 1, "cumulative": e, "this_day": day})
        out[s] = rows
    return out


@router.get("/days", summary="Per-day counters per side, cumulative and day-over-day")
async def days() -> dict[str, Any]:
    return day_table()


@router.get("/learning", summary="Warm-up: what the forecaster learnt for one station")
async def learning(station: str) -> dict[str, Any]:
    g = recording()["guardian"]
    ids = [s["id"] for s in g["stations"]]
    if station not in ids:
        raise HTTPException(404, f"unknown station {station}")
    i = ids.index(station)
    lr = g["learning"]
    return {
        "station_id": station,
        "warmup_days": g["warmup_days"],
        "mae_by_day": [
            {
                "day": d["day"],
                "date": d["date"],
                "station_mae": lr["station_mae"][i][d["day"] - 1],
                "fleet_mae": d["mae"],
            }
            for d in lr["days"]
        ],
        "hourly_first_day": _hourly(lr, 2, i),
        "hourly_last_day": _hourly(lr, g["warmup_days"], i),
    }


def _hourly(lr: dict[str, Any], day: int, i: int) -> list[dict[str, Any]]:
    return [
        {"hour": h, "forecast_p50": p50[i], "actual": act[i]}
        for h, p50, act in lr["hourly"].get(str(day), [])
    ]


def warmup_story() -> dict[str, Any]:
    rec = recording()
    g, b = rec["guardian"], rec["baseline"]
    lr = g["learning"]
    curve = lr["days"]
    W = g["warmup_days"]

    def week(lo: int, hi: int) -> dict[str, Any]:
        ds = [d for d in curve if lo <= d["day"] <= hi and d["mae"] is not None]
        if not ds:
            return {}
        return {
            "days": f"{lo}-{hi}",
            "mean_mae": round(sum(d["mae"] for d in ds) / len(ds), 3),
            "mean_p90_coverage": round(sum(d["p90_coverage"] for d in ds) / len(ds), 3),
        }

    ids = [s["id"] for s in g["stations"]]
    busiest = ids.index(g["closure"]["neighbour_id"])  # the station the closure leans on
    last = curve[-1]
    return {
        "warmup_start": g["warmup_start"],
        "warmup_days": W,
        "seed": g["seed"],
        "batteries": g["batteries"],
        "learning_curve": curve,
        "week_1": week(1, min(7, W)),
        "week_2": week(8, W) if W > 7 else {},
        "warmup_totals": {"baseline": b["warmup_counters"], "guardian": g["warmup_counters"]},
        "day_2_vs_last": {
            "station_id": g["stations"][busiest]["id"],
            "day_2": _hourly(lr, 2, busiest),
            f"day_{W}": _hourly(lr, W, busiest),
        },
        "figures": [
            "docs/figures/warmup/learning_curve.png",
            "docs/figures/warmup/day2_vs_last.png",
        ],
        "hand_off": (
            f"After {W} days of history the next-hour forecast misses by {last['mae']} swaps per "
            f"station-hour and the P90 covers {round(100 * (last['p90_coverage'] or 0))} % of "
            f"hours. From here the demo starts: {g['demo_start']}."
        ),
    }


@router.get("/warmup-story", summary="How the forecaster learnt during the warm-up")
async def get_warmup_story() -> dict[str, Any]:
    return warmup_story()


@notif_router.get(
    "/{driver_id}/notifications",
    summary="Notifications sent to a driver (twin demo recording)",
    dependencies=[require("driver", "company")],
)
async def notifications(driver_id: str) -> dict[str, Any]:
    rec = recording()
    return {
        "driver_id": driver_id,
        "notifications": [
            n for n in rec["guardian"]["notifications"] if n["driver_id"] == driver_id
        ],
    }
