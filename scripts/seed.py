"""Write static entities (stations, drivers, batteries) for the configured world to the DB.

Same seed + config as the simulator => same IDs. Re-running updates rows in place.

    uv run python scripts/seed.py [--batteries N] [--seed S]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time

import asyncpg

from bg.common.config import load_params, load_sim_config, settings
from bg.common.logging import kv, setup_logging
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.world import World, sim_start

log = logging.getLogger("bg.seed")


async def upsert(conn: asyncpg.Connection, table: str, key: str, rows: list[dict]) -> None:
    if not rows:
        return
    cols = list(rows[0])
    stage = f"{table}_seed_stage"
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != key)
    async with conn.transaction():
        await conn.execute(
            f"CREATE TEMP TABLE {stage} (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP"
        )
        await conn.copy_records_to_table(
            stage, records=[tuple(r[c] for c in cols) for r in rows], columns=cols
        )
        await conn.execute(
            f"INSERT INTO {table} ({', '.join(cols)}) SELECT {', '.join(cols)} FROM {stage} "
            f"ON CONFLICT ({key}) DO UPDATE SET {updates}"
        )


async def main(batteries: int | None, seed: int | None) -> None:
    cfg, params = load_sim_config(), load_params()
    t0 = time.monotonic()
    world = World(
        cfg,
        params,
        BaselinePolicy(params),
        sim_start(cfg, "realtime"),
        n_batteries=batteries,
        seed=seed,
    )
    conn = await asyncpg.connect(settings().pg_dsn)
    try:
        await upsert(conn, "stations", "station_id", world.station_rows())
        await upsert(conn, "drivers", "driver_id", world.driver_rows())
        await upsert(conn, "batteries", "battery_id", world.battery_rows())
    finally:
        await conn.close()
    log.info(
        "seeded %s",
        kv(
            stations=world.stations.n,
            drivers=world.drivers.n,
            batteries=world.n,
            seconds=round(time.monotonic() - t0, 1),
        ),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--batteries", type=int, default=None)
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()
    setup_logging(settings().log_level)
    asyncio.run(main(a.batteries, a.seed))
