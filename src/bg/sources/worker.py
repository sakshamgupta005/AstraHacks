"""Sources worker: runs the replay_file and external_producer adapters, and starts or
stops each one within ~1 s of it being switched in Redis `sources:active` (no restart).
The simulator source is the sim service itself (it reads the same set).

    python -m bg.sources.worker
"""

from __future__ import annotations

import abc
import asyncio
import contextlib
import csv
import logging
import time
from datetime import datetime
from typing import Any

import orjson
from pydantic import ValidationError

from bg.common.config import project_root, settings
from bg.common.logging import kv, setup_logging
from bg.common.schemas import TOPIC_TELEMETRY, BatteryTelemetry
from bg.sources import active, map_record, registry

log = logging.getLogger("bg.sources")


class DataSource(abc.ABC):
    """A feed that ends up on telemetry.v1 in our schema."""

    kind: str = "abstract"

    def __init__(self, name: str, spec: dict[str, Any], producer, redis):
        self.name, self.spec, self.producer, self.redis = name, spec, producer, redis
        self.n_in = self.n_out = self.n_invalid = 0

    async def emit(self, rec: dict[str, Any]) -> None:
        try:
            msg = BatteryTelemetry.model_validate(rec)
        except ValidationError:
            self.n_invalid += 1
            return
        body = orjson.dumps(msg.model_dump(mode="json", exclude_none=True))
        await self.producer.send(TOPIC_TELEMETRY, body, key=msg.battery_id.encode())
        self.n_out += 1

    async def publish_stats(self) -> None:
        await self.redis.hset(
            f"sources:stats:{self.name}",
            mapping={
                "kind": self.kind,
                "in": self.n_in,
                "out": self.n_out,
                "invalid": self.n_invalid,
                "updated_at": time.time(),
            },
        )
        await self.redis.expire(f"sources:stats:{self.name}", 30)

    @abc.abstractmethod
    async def run(self) -> None: ...


class ExternalProducerSource(DataSource):
    """Consumes a foreign topic, maps names/units via config/source_mapping.yaml."""

    kind = "external_producer"

    async def run(self) -> None:
        from aiokafka import AIOKafkaConsumer

        c = AIOKafkaConsumer(
            self.spec["topic"],
            bootstrap_servers=settings().kafka_bootstrap,
            group_id=f"bg-source-{self.name}",
            auto_offset_reset="latest",
        )
        await c.start()
        try:
            while True:
                batch = await c.getmany(timeout_ms=200, max_records=2000)
                for msgs in batch.values():
                    for m in msgs:
                        self.n_in += 1
                        try:
                            rec = map_record(orjson.loads(m.value), self.spec)
                        except (orjson.JSONDecodeError, ValueError, TypeError, KeyError):
                            self.n_invalid += 1
                            continue
                        await self.emit(rec)
                await self.producer.flush()
        finally:
            await c.stop()


class ReplayFileSource(DataSource):
    """Replays a CSV/Parquet file in our schema, keeping the gaps between readings
    (divided by `speed`)."""

    kind = "replay_file"

    def rows(self) -> list[dict[str, Any]]:
        path = project_root() / self.spec["path"]
        if path.suffix == ".parquet":
            import pyarrow.parquet as pq

            rows = pq.read_table(path).to_pylist()
        else:
            with path.open(newline="", encoding="utf-8") as f:
                rows = [
                    {k: v for k, v in r.items() if v not in ("", None)} for r in csv.DictReader(f)
                ]
        return sorted(rows, key=lambda r: str(r["ts"]))

    async def run(self) -> None:
        rows = self.rows()
        speed = float(self.spec.get("speed", 1))
        t0 = time.monotonic()
        first = None
        for r in rows:
            ts = datetime.fromisoformat(str(r["ts"]).replace("Z", "+00:00"))
            first = first or ts
            due = t0 + (ts - first).total_seconds() / speed
            if (d := due - time.monotonic()) > 0:
                await self.producer.flush()
                await asyncio.sleep(d)
            self.n_in += 1
            await self.emit(r)
        await self.producer.flush()
        log.info("replay done %s", kv(source=self.name, rows=len(rows)))


KINDS = {"external_producer": ExternalProducerSource, "replay_file": ReplayFileSource}


async def amain() -> None:
    import redis.asyncio as aioredis
    from aiokafka import AIOKafkaProducer

    cfg = settings()
    r = aioredis.from_url(cfg.redis_url, decode_responses=True)
    prod = AIOKafkaProducer(bootstrap_servers=cfg.kafka_bootstrap, linger_ms=20)
    await prod.start()
    running: dict[str, tuple[DataSource, asyncio.Task]] = {}
    backoff: dict[str, float] = {}
    try:
        while True:
            want = {n for n in await active(r) if registry().get(n, {}).get("kind") in KINDS}
            for n in want - running.keys() - {k for k, t in backoff.items() if t > time.time()}:
                spec = registry()[n]
                src = KINDS[spec["kind"]](n, spec, prod, r)
                running[n] = (src, asyncio.create_task(src.run()))
                log.info("started %s", kv(source=n, kind=spec["kind"]))
            for n in list(running):
                src, task = running[n]
                if n not in want or task.done():
                    if task.done() and not task.cancelled() and task.exception():
                        log.error("source %s failed: %r", n, task.exception())
                        backoff[n] = time.time() + 10
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
                    await src.publish_stats()
                    del running[n]
                    log.info("stopped %s", kv(source=n))
            for src, _ in running.values():
                await src.publish_stats()
            await r.set("sources:worker:heartbeat", time.time(), ex=10)
            await asyncio.sleep(0.5)
    finally:
        await prod.stop()
        await r.aclose()


def main() -> None:
    setup_logging(settings().log_level)
    asyncio.run(amain())


if __name__ == "__main__":
    main()
