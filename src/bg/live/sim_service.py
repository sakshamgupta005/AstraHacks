"""Live simulator service: the `simulator` data source.

1. History (optional): fast-forwards `--history-hours` as fast as it can, publishing swaps
   and charge sessions and telemetry every `--history-report-s`, so the forecast and the
   ledger have a past when the demo opens.
2. Live: steps the world against a clock read from Redis `sim:clock`
   ({speed: 1|60|600, paused: 0|1}, set through /v1/sim/clock). Telemetry stays at the
   30 s sim-time cadence; at high speed the service runs as fast as it can and reports the
   speed it actually achieves (`achieved_speed`) rather than pretending.
3. Publishes only while `simulator` is in `sources:active` (switch via /v1/sources).

    python -m bg.live.sim_service [--batteries 50000] [--history-hours 26] [--minutes 0]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time
from datetime import datetime, timedelta

from bg.common.config import load_params, load_sim_config, settings
from bg.common.logging import kv, setup_logging
from bg.common.schemas import TOPIC_CHARGE_SESSIONS, TOPIC_SWAPS, TOPIC_TELEMETRY
from bg.sim.policies.scheduler import OvernightScheduler
from bg.sim.runner import KafkaSink
from bg.sim.world import World, iso
from bg.sources import active

log = logging.getLogger("bg.live.sim")
CLOCK = "sim:clock"
REPORT_S = 30.0


async def publish(sink, world: World, ev, due) -> None:
    for rec in world.telemetry(due):
        await sink.send(TOPIC_TELEMETRY, rec["battery_id"], rec)
    for sw in ev.swaps:
        await sink.send(TOPIC_SWAPS, sw["station_id"], sw)
    for cs in ev.sessions:
        await sink.send(TOPIC_CHARGE_SESSIONS, cs["battery_id"], cs)


async def amain(a: argparse.Namespace) -> None:
    import redis.asyncio as aioredis

    cfg, params = load_sim_config(), load_params()
    start = datetime.fromisoformat(a.start) if a.start else datetime.now().astimezone()
    start = start - timedelta(hours=a.history_hours)
    world = World(cfg, params, OvernightScheduler(params), start, a.batteries, a.seed)
    st = settings()
    r = aioredis.from_url(st.redis_url, decode_responses=True)
    pc = cfg["producer"]
    sink = KafkaSink(st.kafka_bootstrap, pc["linger_ms"], pc["max_batch_size"])
    await sink.start()
    import asyncpg

    from bg.fleet import registry

    pool = await asyncpg.create_pool(st.pg_dsn, min_size=1, max_size=2)
    await r.hsetnx(CLOCK, "speed", 1)
    await r.hsetnx(CLOCK, "paused", 0)
    log.info(
        "world %s",
        kv(
            batteries=world.n,
            drivers=world.drivers.n,
            stations=world.stations.n,
            start=iso(world.now),
        ),
    )
    try:
        # 1. history, as fast as possible
        el, t0 = 0.0, time.monotonic()
        while el < a.history_hours * 3600:
            ev = world.step(60.0)
            due = world.due_for_report(el, el + 60.0, a.history_report_s)
            el += 60.0
            await publish(sink, world, ev, due)
            await sink.flush()
        log.info(
            "history done %s",
            kv(hours=a.history_hours, sent=sink.sent, wall_s=round(time.monotonic() - t0, 1)),
        )
        if a.history_only:
            return
        # 2. live
        el_live, wall_anchor, sim_anchor = 0.0, time.monotonic(), 0.0
        last_stat, sent0, el0 = time.monotonic(), sink.sent, 0.0
        last_speed = None
        t_end = time.monotonic() + a.minutes * 60 if a.minutes else None
        while t_end is None or time.monotonic() < t_end:
            clk = await r.hgetall(CLOCK)
            speed = max(float(clk.get("speed", 1)), 0.1)
            paused = clk.get("paused", "0") == "1" or "simulator" not in await active(r)
            if paused or speed != last_speed:  # re-anchor pacing on pause or speed change
                wall_anchor, sim_anchor, last_speed = time.monotonic(), el_live, speed
                if paused:
                    await r.hset(CLOCK, mapping={"sim_ts": iso(world.now), "achieved_speed": 0})
                    await asyncio.sleep(0.2)
                    continue
            tick = min(REPORT_S, max(1.0, speed / 2))
            target = sim_anchor + (time.monotonic() - wall_anchor) * speed
            if el_live >= target:
                await asyncio.sleep(min((el_live - target) / speed, 0.2))
                continue
            await registry.drain(r, world)  # company fleet commands, applied by the one writer
            ev = world.step(tick)
            due = world.due_for_report(el + el_live, el + el_live + tick, REPORT_S)
            el_live += tick
            await publish(sink, world, ev, due)
            await sink.flush()
            now = time.monotonic()
            if now - last_stat >= 1.0:
                await registry.persist(pool, world)
                await r.hset(
                    CLOCK,
                    mapping={
                        "sim_ts": iso(world.now),
                        "achieved_speed": round((el_live - el0) / (now - last_stat), 1),
                        "sim_msgs_per_s": round((sink.sent - sent0) / (now - last_stat), 1),
                        "batteries": world.n,
                        "updated_at": time.time(),
                    },
                )
                last_stat, sent0, el0 = now, sink.sent, el_live
    finally:
        await registry.persist(pool, world)
        await pool.close()
        await sink.stop()
        await r.aclose()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--batteries", type=int, default=None)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--start", default=None, help="live start (ISO); default: now")
    ap.add_argument("--history-hours", type=float, default=26.0)
    ap.add_argument("--history-report-s", type=float, default=1800.0)
    ap.add_argument("--minutes", type=float, default=0.0, help="stop after (0 = never)")
    ap.add_argument("--history-only", action="store_true", help="seed history, then exit")
    a = ap.parse_args()
    setup_logging(settings().log_level)
    asyncio.run(amain(a))


if __name__ == "__main__":
    main()
