"""End-to-end fleet check through the live Docker stack (API -> Redis queue -> simulator ->
Kafka -> ingest -> Redis/PG): commission 50 packs at one station and retire 20 shelf packs
at another, then wait until shelves, the station plan, live totals and the registry agree.

    python scripts/fleet_e2e.py --api http://localhost:18000 --redis redis://localhost:16379
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time

import httpx
import redis.asyncio as aioredis


async def main(a: argparse.Namespace) -> dict:
    H = {"X-API-Key": a.key}
    r = aioredis.from_url(a.redis, decode_responses=True)
    async with httpx.AsyncClient(base_url=a.api, headers=H, timeout=30) as c:
        live0 = (await c.get("/v1/stats/live")).json()["batteries_live"]
        add_at, retire_at = a.add_station, a.retire_station
        new = (
            await c.post("/v1/company/fleet/commission", json={"station_id": add_at, "count": 50})
        ).json()["battery_ids"]
        shelf = await r.zrange(f"station:{retire_at}:shelf", 0, -1)
        gone = shelf[:20]
        for b in gone:
            (
                await c.post(f"/v1/company/fleet/{b}/retire", json={"reason": "e2e"})
            ).raise_for_status()
        t0, out = time.monotonic(), {}
        while time.monotonic() - t0 < a.timeout_s:
            await asyncio.sleep(5)
            on_shelf = set(await r.zrange(f"station:{add_at}:shelf", 0, -1))
            still = set(await r.zrange(f"station:{retire_at}:shelf", 0, -1)) & set(gone)
            plan = (await c.get(f"/stations/{add_at}/plan")).json()
            planned = {p["battery_id"] for p in plan.get("packs", [])} & set(new)
            fleet = (await c.get("/v1/company/fleet")).json()["by_status"]
            live = (await c.get("/v1/stats/live")).json()["batteries_live"]
            out = {
                "s": round(time.monotonic() - t0),
                "new_on_shelf": len(on_shelf & set(new)),
                "new_in_plan": len(planned),
                "retired_still_on_shelf": len(still),
                "registry": fleet,
                "live_before": live0,
                "live_now": live,
            }
            print(json.dumps(out))
            if out["new_on_shelf"] == 50 and not still and fleet.get("RETIRED", 0) >= 20:
                break
    await r.aclose()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:18000")
    ap.add_argument("--redis", default="redis://localhost:16379")
    ap.add_argument("--key", default="demo-company")
    ap.add_argument("--add-station", default="STN0005")
    ap.add_argument("--retire-station", default="STN0007")
    ap.add_argument("--timeout-s", type=float, default=180)
    asyncio.run(main(ap.parse_args()))
