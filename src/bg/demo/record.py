"""Twin demo recording: the same simulated city run twice, today's charging vs Guardian.

    python scripts/demo_record.py [--scenario demo/scenario.yaml] [--batteries N] [--name x]

Both sides use the same seed, so drivers, weather and demand are identical (common random
numbers; the driver stream never depends on the policy). Each side runs a warm-up of
`warmup_days` strictly before the demo days (the forecaster learns there), then the demo
days are recorded as frames every `frame_min` sim-minutes:
- counters: rupees_lost (true wear valued at the pack cost), stranded, packs_full (full
  packs sitting on shelves), swaps, partial_swaps, wait_min, wasted_trips;
- per station: full packs and stock, and whether it is closed.
A neighbour closure is set on `closure.day`; if `closure.announced`, it is announced at
`announce_day` `announce_hour`: Guardian's scheduler pre-charges the neighbour and habitual
drivers get a notification (`follow_rate` act on it). Baseline is today's world: no
notification, no nudges, no partial-pack offer.

A third run, Guardian without notifications, is measured (counters per day) but not played.
Playback (`bg.api.v1.demo`) reads only these files: it works with no database or Redis.
"""

from __future__ import annotations

import gzip
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from bg.common.config import load_params, load_sim_config, project_root
from bg.ledger.scores import ScoreParams

SIDES = ("baseline", "guardian", "guardian_no_notify")
COUNTERS = (
    "rupees_lost",
    "stranded",
    "packs_full",
    "swaps",
    "partial_swaps",
    "wait_min",
    "wasted_trips",
)


def load_scenario(path: Path | None = None) -> dict[str, Any]:
    p = path or project_root() / "demo" / "scenario.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def _pick_closure_station(world) -> int:
    """A typical regular (not 24 h) station: the median by habitual drivers. Closing the
    busiest one would double its neighbour's load, which no stock plan can absorb."""
    homes = np.bincount(world.drivers.home, minlength=world.stations.n)
    reg = np.nonzero(~world.is24)[0]
    order = reg[np.argsort(homes[reg], kind="stable")]
    return int(order[len(order) // 2])


def _accrued(world) -> float:
    t = world.truth
    return float(t.cal_by_bucket.sum() + t.cyc_by_bucket.sum())


def _counters(world, sp: ScoreParams, wear0: float, c0: dict[str, float]) -> dict[str, float]:
    c = world.counters
    inv, full = world.inventory, world.full_soc
    packs_full = sum(
        1 for s in range(world.stations.n) for b in inv.ready[s] if world.soc[b] >= full
    )
    raw = {
        "stranded": c.stranded,
        "swaps": c.swaps,
        "partial_swaps": c.partial_swaps,
        "wait_min": c.offer_wait_min + c.closure_detour_min,
        "wasted_trips": c.closure_wasted_trips,
    }
    out = {k: round(float(v - c0.get(k, 0)), 1) for k, v in raw.items()}
    out["rupees_lost"] = round(float(sp.rupees(_accrued(world) - wear0)), 0)
    out["packs_full"] = packs_full
    return out


def _station_snapshot(world) -> list[list[int]]:
    inv, full = world.inventory, world.full_soc
    closed = {c["station"] for c in world.closures if c["start"] <= world.now < c["end"]}
    return [
        [sum(world.soc[b] >= full for b in inv.ready[s]), inv.stock(s), int(s in closed)]
        for s in range(world.stations.n)
    ]


def _learning(policy, world, start: datetime, days: int) -> dict[str, Any]:
    """Next-hour forecast vs actual per warm-up day (fleet and per station)."""
    if not getattr(policy, "_fc_log", None):
        return {}
    fp = policy.fc.fp
    t = np.array([x[0] for x in policy._swap_log])
    st = np.array([x[1] for x in policy._swap_log])
    order = np.argsort(t, kind="stable")
    t, st = t[order], st[order]
    n_s = world.stations.n
    err = np.zeros((days, n_s))
    cov = np.zeros((days, n_s))
    cnt = np.zeros(days)
    hourly: dict[int, list] = {}  # day -> [(local hour, p50 per station, actual per station)]
    seen: set[tuple[int, int]] = set()
    off = (start - world.start_ts).total_seconds()
    for el, p50 in policy._fc_log:
        d = int((el - off) // 86400)
        if d < 0 or d >= days or el + 3600 > t[-1]:
            continue
        i0, i1 = np.searchsorted(t, [el, el + 3600.0])
        act = np.bincount(st[i0:i1], minlength=n_s)
        p90 = p50 + fp.z90_short * np.sqrt(fp.phi * p50 + fp.phi0)
        err[d] += np.abs(act - p50)
        cov[d] += act <= p90
        cnt[d] += 1
        h = int(((el - off) % 86400) // 3600)
        if (d, h) not in seen:
            seen.add((d, h))
            hourly.setdefault(d, []).append((h, p50.round(2).tolist(), act.tolist()))
    ok = cnt > 0
    per_station_mae = np.where(ok[:, None], err / np.maximum(cnt, 1)[:, None], np.nan)
    return {
        "days": [
            {
                "day": d + 1,
                "date": (start + timedelta(days=d)).date().isoformat(),
                "mae": None if not ok[d] else round(float(per_station_mae[d].mean()), 3),
                "p90_coverage": None
                if not ok[d]
                else round(float(cov[d].sum() / (cnt[d] * n_s)), 3),
            }
            for d in range(days)
        ],
        "station_mae": [
            [None if np.isnan(v) else round(float(v), 3) for v in row] for row in per_station_mae.T
        ],
        "hourly": {str(d + 1): hourly.get(d, []) for d in range(days)},
    }


def record_side(side: str, sc: dict[str, Any], batteries: int) -> dict[str, Any]:
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.policies.scheduler import OvernightScheduler
    from bg.sim.world import World

    t_wall = time.monotonic()
    cfg, params = load_sim_config(), load_params()
    guardian = side != "baseline"
    if guardian:
        params.override("partial_offer.enabled", 1)
    policy = OvernightScheduler(params) if guardian else BaselinePolicy(params)
    demo_start = datetime.fromisoformat(sc["demo_start_local"]).replace(tzinfo=UTC)
    tz = timedelta(hours=cfg["world"]["timezone_offset_hours"])
    demo_start -= tz  # local midnight -> UTC
    warm = int(sc["warmup_days"])
    start = demo_start - timedelta(days=warm)
    world = World(cfg, params, policy, start, batteries, int(sc["seed"]))
    if guardian and sc.get("nudges", True):
        from bg.loyalty.nudges import Nudges

        world.nudges = Nudges(world, params)
    cl = sc["closure"]
    s_closed = _pick_closure_station(world) if cl["station"] == "auto" else int(cl["station"])
    c_start = demo_start + timedelta(days=int(cl["day"]) - 1)
    ann = None
    if cl.get("announced", True):
        ann = demo_start + timedelta(days=int(cl["announce_day"]) - 1, hours=cl["announce_hour"])
    world.closures = [
        {
            "station": s_closed,
            "start": c_start,
            "end": c_start + timedelta(days=1),
            "announced_at": ann,
        }
    ]
    world.notify = side == "guardian"
    world.follow_rate = float(cl["follow_rate"])
    tick = float(cfg["modes"]["fast_forward"]["tick_s"])
    sp = ScoreParams.from_params(params)

    while world.now < demo_start:
        world.step(tick)
    learning = _learning(policy, world, start, warm) if guardian else {}
    warm_counters = {
        "swaps": world.counters.swaps,
        "stranded": world.counters.stranded,
        "partial_swaps": world.counters.partial_swaps,
        "rupees_lost": round(float(sp.rupees(_accrued(world))), 0),
    }

    wear0 = _accrued(world)
    c0 = {
        "stranded": world.counters.stranded,
        "swaps": world.counters.swaps,
        "partial_swaps": world.counters.partial_swaps,
        "wait_min": world.counters.offer_wait_min + world.counters.closure_detour_min,
        "wasted_trips": world.counters.closure_wasted_trips,
    }
    frame_s = float(sc["frame_min"]) * 60.0
    days = []
    for d in range(int(sc["demo_days"])):
        frames = []
        day_end = demo_start + timedelta(days=d + 1)
        next_frame = world.now
        while world.now < day_end:
            if world.now >= next_frame:
                frames.append(
                    {
                        "t": (world.now + tz).strftime("%H:%M"),
                        "c": _counters(world, sp, wear0, c0),
                        "s": _station_snapshot(world),
                    }
                )
                next_frame += timedelta(seconds=frame_s)
            world.step(tick)
        days.append(
            {
                "day": d + 1,
                "date": (demo_start + timedelta(days=d)).date().isoformat(),
                "frames": frames,
                "end": _counters(world, sp, wear0, c0),
            }
        )
    return {
        "side": side,
        "seed": int(sc["seed"]),
        "batteries": batteries,
        "warmup_days": warm,
        "warmup_start": (start + tz).date().isoformat(),
        "demo_start": (demo_start + tz).date().isoformat(),
        "closure": {
            "station_id": world.station_ids[s_closed],
            "neighbour_id": world.station_ids[int(world.stations.nearest_other[s_closed])],
            "day": int(cl["day"]),
            "announced_at_local": None if ann is None else (ann + tz).isoformat(),
            "habitual_drivers": int((world.drivers.home == s_closed).sum()),
        },
        "stations": [
            {
                "id": world.station_ids[i],
                "lat": round(float(world.stations.lat[i]), 5),
                "lon": round(float(world.stations.lon[i]), 5),
            }
            for i in range(world.stations.n)
        ],
        "warmup_counters": warm_counters,
        "learning": learning,
        "days": days,
        "notifications": world.notifications,
        "nudges": world.nudges.summary(world, float(sc["demo_days"]) + warm)
        if world.nudges
        else {},
        "wall_s": round(time.monotonic() - t_wall, 1),
    }


def write(out: Path, sides: dict[str, dict[str, Any]], sc: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, rec in sides.items():
        with gzip.open(out / f"{name}.json.gz", "wt", encoding="utf-8") as f:
            json.dump(rec, f, separators=(",", ":"), default=lambda o: o.item())
    g = sides["guardian"]
    meta = {
        "scenario": sc,
        "batteries": g["batteries"],
        "seed": g["seed"],
        "warmup_days": g["warmup_days"],
        "warmup_start": g["warmup_start"],
        "demo_start": g["demo_start"],
        "closure": g["closure"],
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "wall_s": {k: v["wall_s"] for k, v in sides.items()},
        "day_end": {k: [d["end"] for d in v["days"]] for k, v in sides.items()},
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
