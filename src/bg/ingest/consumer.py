"""Batching Kafka consumers.

    python -m bg.ingest.consumer --stream all          # telemetry + swaps + charge sessions
    python -m bg.ingest.consumer --stream telemetry    # run more of these to scale out

Each batch flushes at INGEST_BATCH_MAX messages or INGEST_BATCH_MS, whichever is first.
Offsets are committed only after the DB (and Redis) writes succeed: at-least-once
delivery, made idempotent by the DB primary keys.

Metrics (Redis):
- `ingest:stats:{worker}:{stream}` hash, refreshed every second, 10 s TTL
- `ingest:batches` list of "epoch_ms,write_latency_ms,n_msgs,time_lag_ms" (capped)
  write_latency = parse + DB + Redis + commit for one batch
  time_lag      = commit time - Kafka timestamp of the oldest message in the batch
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import asyncpg
import redis.asyncio as aioredis
from aiokafka import AIOKafkaConsumer, TopicPartition
from pydantic import BaseModel, ValidationError

from bg.common.config import Settings, settings
from bg.common.logging import kv, setup_logging
from bg.common.schemas import (
    TOPIC_CHARGE_SESSIONS,
    TOPIC_SWAPS,
    TOPIC_TELEMETRY,
    BatteryTelemetry,
    ChargeSession,
    SwapEvent,
)
from bg.ingest import writers

log = logging.getLogger("bg.ingest")

BATCH_LIST_KEY = "ingest:batches"
BATCH_LIST_CAP = 200_000
STATS_TTL_S = 10
RETRY_MAX_S = 10.0

Handler = Callable[[list[Any]], Awaitable[int]]


@dataclass
class StreamSpec:
    name: str
    topic: str
    group: str
    model: type[BaseModel]


STREAMS = {
    "telemetry": StreamSpec("telemetry", TOPIC_TELEMETRY, "bg-ingest-telemetry", BatteryTelemetry),
    "swaps": StreamSpec("swaps", TOPIC_SWAPS, "bg-ingest-swaps", SwapEvent),
    "charge_sessions": StreamSpec(
        "charge_sessions", TOPIC_CHARGE_SESSIONS, "bg-ingest-charge-sessions", ChargeSession
    ),
}


@dataclass
class Stats:
    msgs_total: int = 0
    inserted_total: int = 0
    invalid_total: int = 0
    batches_total: int = 0
    last_time_lag_s: float = 0.0
    offset_lag: int = 0
    latencies_ms: deque = field(default_factory=lambda: deque(maxlen=500))
    window: deque = field(default_factory=lambda: deque(maxlen=64))  # (t, msgs_total)

    def rate(self) -> float:
        if len(self.window) < 2:
            return 0.0
        (t0, n0), (t1, n1) = self.window[0], self.window[-1]
        return (n1 - n0) / (t1 - t0) if t1 > t0 else 0.0

    def pct(self, q: float) -> float:
        if not self.latencies_ms:
            return 0.0
        xs = sorted(self.latencies_ms)
        return xs[min(len(xs) - 1, int(q * len(xs)))]


def parse_batch(model: type[BaseModel], values: list[bytes]) -> tuple[list[Any], int]:
    """Validate raw message values. Returns (records, n_invalid); bad messages are skipped."""
    out, bad = [], 0
    for v in values:
        try:
            out.append(model.model_validate_json(v))
        except ValidationError:
            bad += 1
    return out, bad


def make_handler(spec: StreamSpec, pool: Any, live: writers.RedisLiveWriter | None) -> Handler:
    if spec.name == "telemetry":

        async def handle(records: list[Any]) -> int:
            recs = writers.dedupe_telemetry(records)
            inserted = await writers.write_telemetry(pool, recs)
            if live is not None:
                await live.write(recs)
            return inserted

        return handle
    if spec.name == "swaps":
        return lambda records: writers.write_swaps(pool, records)
    return lambda records: writers.write_charge_sessions(pool, records)


async def _with_retry(fn: Callable[[], Awaitable[int]], what: str) -> int:
    delay = 0.2
    while True:
        try:
            return await fn()
        except (OSError, asyncpg.PostgresError, aioredis.RedisError) as e:
            log.warning("write failed, retrying %s", kv(what=what, err=repr(e), delay_s=delay))
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX_S)


class BatchConsumer:
    def __init__(
        self,
        spec: StreamSpec,
        cfg: Settings,
        pool: Any,
        redis: Any,
        worker_id: str,
        group: str | None = None,
        from_latest: bool = False,
    ):
        self.spec = spec
        self.cfg = cfg
        self.redis = redis
        self.worker_id = worker_id
        self.stats = Stats()
        live = writers.RedisLiveWriter(redis) if spec.name == "telemetry" else None
        self.handler = make_handler(spec, pool, live)
        self.consumer = AIOKafkaConsumer(
            spec.topic,
            bootstrap_servers=cfg.kafka_bootstrap,
            group_id=group or spec.group,
            enable_auto_commit=False,
            auto_offset_reset="latest" if from_latest else "earliest",
            max_partition_fetch_bytes=4 * 1024 * 1024,
            fetch_max_bytes=32 * 1024 * 1024,
        )
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        await self.consumer.start()
        stats_task = asyncio.create_task(self._publish_stats_loop())
        try:
            while not self._stop.is_set():
                batch = await self._collect()
                if batch:
                    await self._process(batch)
        finally:
            stats_task.cancel()
            await self.consumer.stop()

    async def _collect(self) -> list[Any]:
        """Gather messages until batch_max or batch_ms, whichever comes first."""
        batch: list[Any] = []
        deadline = time.monotonic() + self.cfg.ingest_batch_ms / 1000
        while len(batch) < self.cfg.ingest_batch_max and not self._stop.is_set():
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                break
            res = await self.consumer.getmany(
                timeout_ms=remaining_ms, max_records=self.cfg.ingest_batch_max - len(batch)
            )
            for msgs in res.values():
                batch.extend(msgs)
        return batch

    async def _process(self, batch: list[Any]) -> None:
        t0 = time.monotonic()
        records, bad = parse_batch(self.spec.model, [m.value for m in batch])
        inserted = await _with_retry(lambda: self.handler(records), self.spec.name)
        await self.consumer.commit()
        now_ms = time.time() * 1000
        latency_ms = (time.monotonic() - t0) * 1000
        lag_ms = max(0.0, now_ms - min(m.timestamp for m in batch))

        s = self.stats
        s.msgs_total += len(batch)
        s.inserted_total += inserted
        s.invalid_total += bad
        s.batches_total += 1
        s.last_time_lag_s = lag_ms / 1000
        s.latencies_ms.append(latency_ms)
        if bad:
            log.warning("invalid messages skipped %s", kv(stream=self.spec.name, n=bad))
        try:
            await self.redis.lpush(
                BATCH_LIST_KEY,
                f"{int(now_ms)},{latency_ms:.1f},{len(batch)},{lag_ms:.0f},{self.spec.name}",
            )
            await self.redis.ltrim(BATCH_LIST_KEY, 0, BATCH_LIST_CAP - 1)
        except aioredis.RedisError as e:
            log.warning("metrics push failed %s", kv(err=repr(e)))

    async def _offset_lag(self) -> int:
        total = 0
        for tp in self.consumer.assignment():
            hw = self.consumer.highwater(tp)
            if hw is None:
                continue
            pos = await self.consumer.position(TopicPartition(tp.topic, tp.partition))
            total += max(0, hw - pos)
        return total

    async def _publish_stats_loop(self) -> None:
        key = f"ingest:stats:{self.worker_id}:{self.spec.name}"
        last_log = time.monotonic()
        while True:
            await asyncio.sleep(1.0)
            s = self.stats
            s.window.append((time.monotonic(), s.msgs_total))
            try:
                s.offset_lag = await self._offset_lag()
            except Exception as e:  # lag is best-effort; never kill the worker for it
                log.debug("offset lag unavailable %s", kv(err=repr(e)))
            fields = {
                "stream": self.spec.name,
                "worker": self.worker_id,
                "msgs_total": s.msgs_total,
                "inserted_total": s.inserted_total,
                "invalid_total": s.invalid_total,
                "batches_total": s.batches_total,
                "msgs_per_s": round(s.rate(), 1),
                "batch_latency_p50_ms": round(s.pct(0.50), 1),
                "batch_latency_p95_ms": round(s.pct(0.95), 1),
                "time_lag_s": round(s.last_time_lag_s, 3),
                "offset_lag": s.offset_lag,
                "updated_at": time.time(),
            }
            try:
                pipe = self.redis.pipeline(transaction=False)
                pipe.hset(key, mapping=fields)
                pipe.expire(key, STATS_TTL_S)
                await pipe.execute()
            except aioredis.RedisError as e:
                log.warning("stats publish failed %s", kv(err=repr(e)))
            if time.monotonic() - last_log >= 10:
                log.info("stats %s", kv(**{k: v for k, v in fields.items() if k != "updated_at"}))
                last_log = time.monotonic()


async def run(streams: list[str], worker_id: str) -> None:
    cfg = settings()
    pool = await asyncpg.create_pool(cfg.pg_dsn, min_size=2, max_size=2 + len(streams))
    redis = aioredis.from_url(cfg.redis_url)
    consumers = [BatchConsumer(STREAMS[s], cfg, pool, redis, worker_id) for s in streams]
    log.info(
        "ingest starting %s",
        kv(
            worker=worker_id,
            streams=",".join(streams),
            batch_max=cfg.ingest_batch_max,
            batch_ms=cfg.ingest_batch_ms,
        ),
    )
    try:
        await asyncio.gather(*(c.run() for c in consumers))
    finally:
        await pool.close()
        await redis.aclose()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Battery Guardian ingest workers")
    ap.add_argument("--stream", choices=["all", *STREAMS], default="all")
    ap.add_argument("--worker-id", default=f"{socket.gethostname()}-{os.getpid()}")
    args = ap.parse_args(argv)
    setup_logging(settings().log_level)
    streams = list(STREAMS) if args.stream == "all" else [args.stream]
    try:
        asyncio.run(run(streams, args.worker_id))
    except KeyboardInterrupt:
        log.info("stopped")


if __name__ == "__main__":
    main()
