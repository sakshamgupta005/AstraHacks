"""Simulator CLI.

    python -m bg.sim.runner --mode realtime                   # 50k batteries, live
    python -m bg.sim.runner --mode fast-forward --days 7      # build history
    python -m bg.sim.runner --mode realtime --dry-run --minutes 1   # no Kafka

Realtime: one tick per wall second, telemetry stamped with wall-clock UTC.
Fast-forward: coarser ticks and telemetry cadence (see config/sim.yaml), as fast as allowed.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import orjson

from bg.common.config import load_params, load_sim_config, project_root, settings
from bg.common.logging import kv, setup_logging
from bg.common.schemas import TOPIC_CHARGE_SESSIONS, TOPIC_SWAPS, TOPIC_TELEMETRY
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.world import World, iso, sim_start

log = logging.getLogger("bg.sim")


class Sink(Protocol):
    sent: int

    async def start(self) -> None: ...
    async def send(self, topic: str, key: str, value: dict[str, Any]) -> None: ...
    async def flush(self) -> None: ...
    async def stop(self) -> None: ...


class NullSink:
    """Counts messages without sending them (for --dry-run and benchmarks)."""

    def __init__(self) -> None:
        self.sent = 0

    async def start(self) -> None:
        pass

    async def send(self, topic: str, key: str, value: dict[str, Any]) -> None:
        orjson.dumps(value)
        self.sent += 1

    async def flush(self) -> None:
        pass

    async def stop(self) -> None:
        pass


class KafkaSink:
    def __init__(self, bootstrap: str, linger_ms: int, max_batch_size: int):
        from aiokafka import AIOKafkaProducer

        self.producer = AIOKafkaProducer(
            bootstrap_servers=bootstrap,
            linger_ms=linger_ms,
            max_batch_size=max_batch_size,
            acks=1,
        )
        self.sent = 0
        self._pending: list[asyncio.Future] = []

    async def start(self) -> None:
        await self.producer.start()

    async def send(self, topic: str, key: str, value: dict[str, Any]) -> None:
        fut = await self.producer.send(topic, orjson.dumps(value), key=key.encode())
        self._pending.append(fut)
        self.sent += 1

    async def flush(self) -> None:
        """Wait for delivery of everything sent so far (surfaces send errors)."""
        if self._pending:
            pending, self._pending = self._pending, []
            await asyncio.gather(*pending)

    async def stop(self) -> None:
        await self.flush()
        await self.producer.stop()


async def run(args: argparse.Namespace) -> dict[str, Any]:
    cfg = load_sim_config()
    params = load_params()
    mode_key = "realtime" if args.mode == "realtime" else "fast_forward"
    mode_cfg = cfg["modes"][mode_key]
    tick_s = float(args.tick or mode_cfg["tick_s"])
    interval = float(args.report_interval or mode_cfg["report_interval_s"])
    multiplier = float(mode_cfg.get("time_multiplier", 1)) if args.mode != "realtime" else 1.0
    if args.multiplier is not None:
        multiplier = args.multiplier

    world = World(
        cfg,
        params,
        BaselinePolicy(params),
        datetime.fromisoformat(args.start) if args.start else sim_start(cfg, args.mode),
        n_batteries=args.batteries,
        seed=args.seed,
        bad_actors=cfg["bad_actors"] if args.bad_actors else None,
    )
    duration_s = args.minutes * 60 if args.minutes else (args.days * 86400 if args.days else None)
    log.info(
        "world ready %s",
        kv(
            mode=args.mode,
            batteries=world.n,
            drivers=world.drivers.n,
            stations=world.stations.n,
            tick_s=tick_s,
            report_interval_s=interval,
            start=iso(world.now),
            expected_msgs_per_s=round(world.n / interval, 1),
        ),
    )

    if args.dry_run:
        sink: Sink = NullSink()
    else:
        pc = cfg["producer"]
        sink = KafkaSink(settings().kafka_bootstrap, pc["linger_ms"], pc["max_batch_size"])
    await sink.start()

    truth_dir = project_root() / cfg["truth"]["snapshot_dir"]
    truth_every = float(cfg["truth"]["snapshot_every_sim_s"])
    next_truth = truth_every
    elapsed = 0.0
    wall0 = time.monotonic()
    last_log, last_sent = wall0, 0
    late_ticks = 0
    try:
        while duration_s is None or elapsed < duration_s:
            prev = elapsed
            events = world.step(tick_s)
            elapsed += tick_s
            due = world.due_for_report(prev, elapsed, interval)
            for rec in world.telemetry(due):
                await sink.send(TOPIC_TELEMETRY, rec["battery_id"], rec)
            for sw in events.swaps:
                await sink.send(TOPIC_SWAPS, sw["station_id"], sw)
            for cs in events.sessions:
                await sink.send(TOPIC_CHARGE_SESSIONS, cs["battery_id"], cs)
            await sink.flush()

            if elapsed >= next_truth:
                _snapshot(world, truth_dir, args.mode)
                next_truth += truth_every

            # Pacing: hold to the absolute schedule so we don't drift.
            if multiplier > 0:
                target = wall0 + elapsed / multiplier
                delay = target - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                elif delay < -tick_s:
                    late_ticks += 1

            now = time.monotonic()
            if now - last_log >= args.log_every:
                rate = (sink.sent - last_sent) / (now - last_log)
                log.info(
                    "progress %s",
                    kv(
                        sim_ts=iso(world.now),
                        sent=sink.sent,
                        msgs_per_s=round(rate, 1),
                        swaps=world.counters.swaps,
                        partial=world.counters.partial_swaps,
                        stranded=world.counters.stranded,
                        sessions=world.counters.sessions,
                        late_ticks=late_ticks,
                    ),
                )
                last_log, last_sent = now, sink.sent
    finally:
        await sink.stop()
        _snapshot(world, truth_dir, args.mode)

    wall = time.monotonic() - wall0
    summary = {
        "sent": sink.sent,
        "wall_s": round(wall, 1),
        "sim_s": elapsed,
        "msgs_per_s": round(sink.sent / wall, 1) if wall else 0.0,
        "swaps": world.counters.swaps,
        "partial_swaps": world.counters.partial_swaps,
        "stranded": world.counters.stranded,
        "sessions": world.counters.sessions,
        "late_ticks": late_ticks,
    }
    log.info("done %s", kv(**summary))
    return summary


def _snapshot(world: World, truth_dir: Path, mode: str) -> None:
    path = truth_dir / f"aging_truth_{mode}_seed{world.seed}.npz"
    world.truth.snapshot(path, world.battery_ids, iso(world.now))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--mode", choices=["realtime", "fast-forward"], default="realtime")
    ap.add_argument("--batteries", type=int, default=None, help="override world.n_batteries")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--minutes", type=float, default=None, help="sim duration in minutes")
    ap.add_argument("--days", type=float, default=None, help="sim duration in days")
    ap.add_argument("--tick", type=float, default=None, help="override tick length (s)")
    ap.add_argument(
        "--report-interval",
        type=float,
        default=None,
        help="override telemetry interval (s); 10 = 3x the default load",
    )
    ap.add_argument(
        "--multiplier",
        type=float,
        default=None,
        help="sim-seconds per wall-second (0 = as fast as possible)",
    )
    ap.add_argument("--start", default=None, help="fast-forward start (ISO, with timezone)")
    ap.add_argument("--dry-run", action="store_true", help="don't send to Kafka")
    ap.add_argument(
        "--bad-actors", action="store_true", help="plant the bad drivers/shops from sim.yaml"
    )
    ap.add_argument("--log-every", type=float, default=10.0, help="progress log period (s)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    setup_logging(settings().log_level)
    asyncio.run(run(parse_args(argv)))


if __name__ == "__main__":
    main()
