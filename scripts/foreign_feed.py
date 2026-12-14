"""Stand-in for "your real feed": a separate producer with its own battery ids and its own
field names and units (charge_level 0..1, temperature_celsius, gps.lat/lng, status codes).
config/source_mapping.yaml (source `fleetx`) maps it onto our telemetry contract once the
source is switched on (POST /v1/sources/fleetx {"active": true}).

    python scripts/foreign_feed.py [--batteries 200] [--every 2] [--seconds 0]
"""

from __future__ import annotations

import argparse
import asyncio
import random
from datetime import UTC, datetime

import orjson

TOPIC = "ext.fleetx.v1"
# Inside the simulator's Delhi bbox
LAT0, LAT1, LON0, LON1 = 28.45, 28.83, 76.90, 77.30


async def main(a: argparse.Namespace) -> None:
    import os

    from aiokafka import AIOKafkaProducer

    rnd = random.Random(7)
    packs = [
        {
            "device": f"FX-{i:05d}",
            "vehicle": f"FXV-{i:05d}",
            "lat": rnd.uniform(LAT0, LAT1),
            "lng": rnd.uniform(LON0, LON1),
            "charge": rnd.uniform(0.3, 1.0),
            "temp": rnd.uniform(28, 38),
            "cycles": rnd.randint(50, 900),
            "health": rnd.uniform(85, 99),
        }
        for i in range(a.batteries)
    ]
    prod = AIOKafkaProducer(
        bootstrap_servers=os.environ.get("KAFKA_BOOTSTRAP", "localhost:19092"), linger_ms=20
    )
    await prod.start()
    t_end = asyncio.get_event_loop().time() + a.seconds if a.seconds else None
    sent = 0
    try:
        while t_end is None or asyncio.get_event_loop().time() < t_end:
            now = datetime.now(UTC).isoformat()
            for p in packs:
                p["lat"] = min(max(p["lat"] + rnd.gauss(0, 0.001), LAT0), LAT1)
                p["lng"] = min(max(p["lng"] + rnd.gauss(0, 0.001), LON0), LON1)
                p["charge"] = max(p["charge"] - rnd.uniform(0, 0.002), 0.05)
                msg = {
                    "device": p["device"],
                    "vehicle": p["vehicle"],
                    "timestamp": now,
                    "charge_level": round(p["charge"], 4),
                    "temperature_celsius": round(p["temp"] + rnd.gauss(0, 0.3), 2),
                    "pack_voltage": round(48 + 6 * p["charge"], 2),
                    "amps": round(rnd.uniform(5, 25), 2),
                    "health": round(p["health"], 2),
                    "cycles": p["cycles"],
                    "status": "DRIVING",
                    "gps": {"lat": round(p["lat"], 6), "lng": round(p["lng"], 6)},
                }
                await prod.send(TOPIC, orjson.dumps(msg), key=p["device"].encode())
                sent += 1
            await prod.flush()
            print(f"sent {sent}", flush=True)
            await asyncio.sleep(a.every)
    finally:
        await prod.stop()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--batteries", type=int, default=200)
    ap.add_argument("--every", type=float, default=2.0, help="seconds between readings")
    ap.add_argument("--seconds", type=float, default=0, help="stop after this long (0 = never)")
    asyncio.run(main(ap.parse_args()))
