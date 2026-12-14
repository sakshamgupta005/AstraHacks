"""Time how long a foreign feed takes to show up after it is switched on.

    python scripts/foreign_feed_check.py --api http://localhost:18000 \
        --redis redis://localhost:16379 --pg postgresql://bg:bg@localhost:15432/bg \
        --kafka localhost:29092

1. POST /v1/sources/fleetx {"active": true} (company key).
2. Start scripts/foreign_feed.py (200 packs, a reading every 2 s) and note when it starts.
3. Poll every 0.2 s until each of these holds, and print the elapsed seconds:
   - live state: a `battery:FX-*` hash in Redis, which is what /v1/live/ws and the views read;
   - live map: an FX pack in a district set, so it appears in district frames;
   - database: a telemetry row for an FX pack;
   - wear ledger: a wear_ledger row for an FX pack (the ledger closes hourly windows, so
     expect this only after the window closes; we wait at most --ledger-wait-s).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time

import asyncpg
import httpx
import redis.asyncio as aioredis


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--redis", default="redis://localhost:6379")
    ap.add_argument("--pg", default="postgresql://bg:bg@localhost:5432/bg")
    ap.add_argument("--kafka", default="localhost:19092")
    ap.add_argument("--ledger-wait-s", type=float, default=30)
    a = ap.parse_args()
    r = aioredis.from_url(a.redis, decode_responses=True)
    pg = await asyncpg.connect(a.pg)
    async with httpx.AsyncClient(base_url=a.api, headers={"X-API-Key": "demo-company"}) as c:
        (await c.post("/v1/sources/fleetx", json={"active": True})).raise_for_status()
    t0 = time.monotonic()
    feed = subprocess.Popen(
        [sys.executable, "scripts/foreign_feed.py", "--seconds", str(a.ledger_wait_s + 30)],
        env=os.environ | {"KAFKA_BOOTSTRAP": a.kafka},
        stdout=subprocess.DEVNULL,
    )

    async def live():
        async for _ in r.scan_iter(match="battery:FX-*", count=1000):
            return True
        return False

    async def district():
        async for k in r.scan_iter(match="district:*:batteries", count=100):
            async for m in r.sscan_iter(k, match="FX-*", count=1000):
                return bool(m)
        return False

    async def db():
        return bool(
            await pg.fetchval("SELECT 1 FROM telemetry WHERE battery_id LIKE 'FX-%' LIMIT 1")
        )

    async def ledger():
        return bool(
            await pg.fetchval("SELECT 1 FROM wear_ledger WHERE battery_id LIKE 'FX-%' LIMIT 1")
        )

    checks = {"live_state": live, "live_map": district, "database": db, "wear_ledger": ledger}
    got: dict[str, float | None] = {}
    try:
        while len(got) < len(checks) and time.monotonic() - t0 < a.ledger_wait_s:
            for name, f in checks.items():
                if name not in got and await f():
                    got[name] = round(time.monotonic() - t0, 2)
                    print(f"{name}: {got[name]} s after switch-on", flush=True)
            await asyncio.sleep(0.2)
    finally:
        feed.terminate()
        async with httpx.AsyncClient(base_url=a.api, headers={"X-API-Key": "demo-company"}) as c:
            await c.post("/v1/sources/fleetx", json={"active": False})
        await pg.close()
        await r.aclose()
    for name in checks:
        if name not in got:
            print(f"{name}: not within {a.ledger_wait_s:.0f} s")


if __name__ == "__main__":
    asyncio.run(main())
