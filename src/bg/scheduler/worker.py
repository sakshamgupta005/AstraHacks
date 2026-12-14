"""Scheduler worker: every `--interval` s, settle driver intents, then plan every station
from live shelf state with the shared planner (bg.scheduler.core.plan_station) and publish
each plan to Redis (`plan:{station_id}`, JSON, 10 min TTL).

Stats for /v1/stats/live: Redis hash `scheduler:stats` (plans_per_min, last pass time,
stations, intents settled) with a heartbeat TTL, so a dead worker drops out.

    python -m bg.scheduler.worker [--interval 30] [--once]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time
from collections import deque

from bg.common.config import load_params, settings
from bg.common.logging import kv, setup_logging
from bg.forecast.service import fleet_forecast
from bg.loyalty.service import settle_intents
from bg.scheduler.actions import station_actions
from bg.scheduler.core import SchedulerConfig

log = logging.getLogger("bg.scheduler")


async def shelf(r, station_ids: list[str]) -> dict[str, list[dict]]:
    pipe = r.pipeline(transaction=False)
    for s in station_ids:
        pipe.zrange(f"station:{s}:shelf", 0, -1, withscores=True)
    members = await pipe.execute()
    pipe = r.pipeline(transaction=False)
    for m in members:
        for b, _ in m:
            pipe.hget(f"battery:{b}", "state")
    states = iter(await pipe.execute())
    return {
        s: [
            {"battery_id": b, "soc_pct": float(soc), "state": next(states) or "ON_SHELF"}
            for b, soc in m
        ]
        for s, m in zip(station_ids, members, strict=True)
    }


async def run_once(pg, r) -> dict:
    params = load_params()
    cfg = SchedulerConfig.from_params(params)
    full = float(params("charging.full_soc_pct"))
    settled = await settle_intents(pg)
    f = await fleet_forecast(pg)
    if f["now"] is None:
        return {"stations": 0, "settled": settled}
    shelves = await shelf(r, f["ids"])
    pipe = r.pipeline(transaction=False)
    modes: dict[str, int] = {}
    for i, sid in enumerate(f["ids"]):
        st = f["stations"][i]
        plan, rows = station_actions(
            shelves[sid], f["hourly"][i], int(st["n_chargers"]), f["now"], cfg, full
        )
        modes[plan.mode] = modes.get(plan.mode, 0) + 1
        pipe.set(
            f"plan:{sid}",
            json.dumps(
                {
                    "at": f["now"].isoformat(),
                    "mode": plan.mode,
                    "reason": plan.reason,
                    "need_by_hour": plan.need.astype(int).tolist(),
                    "packs": rows,
                }
            ),
            ex=600,
        )
    await pipe.execute()
    return {"stations": len(f["ids"]), "modes": modes, "settled": settled}


async def amain(a: argparse.Namespace) -> None:
    import asyncpg
    import redis.asyncio as aioredis

    cfg = settings()
    pg = await asyncpg.create_pool(cfg.pg_dsn, min_size=1, max_size=4)
    r = aioredis.from_url(cfg.redis_url, decode_responses=True)
    done: deque[tuple[float, int]] = deque()
    try:
        while True:
            t0 = time.monotonic()
            out = await run_once(pg, r)
            wall = time.monotonic() - t0
            now = time.time()
            done.append((now, out["stations"]))
            while done and done[0][0] < now - 60:
                done.popleft()
            await r.hset(
                "scheduler:stats",
                mapping={
                    "plans_per_min": sum(n for _, n in done),
                    "last_pass_s": round(wall, 3),
                    "stations": out["stations"],
                    "modes": json.dumps(out.get("modes", {})),
                    "intents_kept": out["settled"]["kept"],
                    "intents_missed": out["settled"]["missed"],
                    "updated_at": now,
                },
            )
            await r.expire("scheduler:stats", max(int(a.interval * 3), 30))
            log.info(
                "pass %s",
                kv(wall_s=round(wall, 2), **{k: v for k, v in out.items() if k != "modes"}),
            )
            if a.once:
                break
            await asyncio.sleep(max(a.interval - wall, 0.0))
    finally:
        await pg.close()
        await r.aclose()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--interval", type=float, default=30.0)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    setup_logging(settings().log_level)
    asyncio.run(amain(a))


if __name__ == "__main__":
    main()
