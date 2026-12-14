"""End to end: 10k telemetry messages -> Redpanda -> ingest -> TimescaleDB + Redis.

Needs the compose stack (`make up`). Skipped automatically if it isn't reachable.
Uses its own topic, consumer group and battery-id prefix, and cleans up after itself.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from datetime import UTC, datetime, timedelta

import orjson
import pytest

from bg.common.config import settings
from bg.common.schemas import BatteryTelemetry

pytestmark = pytest.mark.integration

N_MSGS = 10_000
N_BATTERIES = 500


async def _stack_up() -> bool:
    import asyncpg
    import redis.asyncio as aioredis

    cfg = settings()
    try:
        conn = await asyncio.wait_for(asyncpg.connect(cfg.pg_dsn), 3)
        await conn.close()
        r = aioredis.from_url(cfg.redis_url)
        await asyncio.wait_for(r.ping(), 3)
        await r.aclose()
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(*cfg.kafka_bootstrap.split(":")), 3
        )
        writer.close()
        return True
    except (OSError, TimeoutError, Exception):
        return False


def _messages(prefix: str) -> list[dict]:
    t0 = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    out = []
    for i in range(N_MSGS):
        b = i % N_BATTERIES
        on_vehicle = b % 2 == 0
        out.append(
            {
                "schema_version": 1,
                "battery_id": f"{prefix}{b:04d}",
                "ts": (t0 + timedelta(seconds=30 * (i // N_BATTERIES))).isoformat(),
                "soc_pct": 50.0,
                "voltage_v": 52.0,
                "current_a": 10.0 if on_vehicle else 0.0,
                "temp_c": 31.0,
                "bms_soh_pct": 95.0,
                "cycle_count": 100,
                "state": "ON_VEHICLE" if on_vehicle else "ON_SHELF",
                "station_id": None if on_vehicle else f"{prefix}STN",
                "vehicle_id": f"{prefix}VEH" if on_vehicle else None,
                "lat": 28.6 if on_vehicle else None,
                "lon": 77.2 if on_vehicle else None,
                "chemistry": "LFP",
                "nominal_kwh": 2.56,
            }
        )
    return out


async def test_end_to_end_10k_messages():
    if not await _stack_up():
        pytest.skip("compose stack not reachable (run `make up`)")

    import asyncpg
    import redis.asyncio as aioredis
    from aiokafka import AIOKafkaProducer
    from aiokafka.admin import AIOKafkaAdminClient, NewTopic

    from bg.ingest.consumer import BatchConsumer, StreamSpec

    cfg = settings()
    run = uuid.uuid4().hex[:8]
    prefix = f"IT{run}-"
    topic = f"it.telemetry.{run}"

    admin = AIOKafkaAdminClient(bootstrap_servers=cfg.kafka_bootstrap)
    await admin.start()
    await admin.create_topics([NewTopic(topic, num_partitions=3, replication_factor=1)])

    pool = await asyncpg.create_pool(cfg.pg_dsn, min_size=1, max_size=3)
    redis = aioredis.from_url(cfg.redis_url)
    try:
        msgs = _messages(prefix)
        for m in msgs[:20]:
            BatteryTelemetry.model_validate(m)

        producer = AIOKafkaProducer(bootstrap_servers=cfg.kafka_bootstrap, linger_ms=10)
        await producer.start()
        try:
            for m in msgs:
                await producer.send(topic, orjson.dumps(m), key=m["battery_id"].encode())
            for m in msgs[:500]:  # re-deliver 500 duplicates: must not create rows
                await producer.send(topic, orjson.dumps(m), key=m["battery_id"].encode())
            await producer.send(topic, b"{garbage", key=b"x")  # invalid: skipped, counted
            await producer.flush()
        finally:
            await producer.stop()

        spec = StreamSpec("telemetry", topic, f"it-group-{run}", BatteryTelemetry)
        consumer = BatchConsumer(spec, cfg, pool, redis, worker_id=f"it-{run}")
        task = asyncio.create_task(consumer.run())
        t0 = time.monotonic()
        while time.monotonic() - t0 < 60 and consumer.stats.msgs_total < N_MSGS + 501:
            await asyncio.sleep(0.5)
        elapsed = time.monotonic() - t0
        consumer.stop()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 10)
        # Count only after the consumer has stopped (its last batch is committed).
        count = await pool.fetchval(
            "SELECT count(*) FROM telemetry WHERE battery_id LIKE $1", prefix + "%"
        )

        assert consumer.stats.msgs_total == N_MSGS + 501
        assert consumer.stats.invalid_total == 1
        assert count == N_MSGS, "every message stored exactly once"
        assert consumer.stats.inserted_total == N_MSGS

        live = await redis.hgetall(f"battery:{prefix}0001")
        assert live[b"state"] == b"ON_SHELF"
        shelf = await redis.zcard(f"station:{prefix}STN:shelf")
        assert shelf == N_BATTERIES // 2
        print(f"\n10k e2e: {elapsed:.1f}s, batches={consumer.stats.batches_total}")
    finally:
        async with pool.acquire() as c:
            # The LIKE scans every chunk; older ones are compressed by now (test-only lift).
            await c.execute("SET timescaledb.max_tuples_decompressed_per_dml_transaction = 0")
            await c.execute("DELETE FROM telemetry WHERE battery_id LIKE $1", prefix + "%")
        keys = [k async for k in redis.scan_iter(match=f"*{prefix}*")]
        keys += [k async for k in redis.scan_iter(match=f"ingest:stats:it-{run}:*")]
        if keys:
            await redis.delete(*keys)
        await admin.delete_topics([topic])
        await admin.close()
        await pool.close()
        await redis.aclose()
