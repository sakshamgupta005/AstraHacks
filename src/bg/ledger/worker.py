"""Ledger worker: telemetry in TimescaleDB -> wear_ledger, in micro-batches.

    python -m bg.ledger.worker            # loop: keep up with ingest
    python -m bg.ledger.worker --once     # process everything that is safe, then exit

Partitions: batteries are split into contiguous battery_id ranges, each with its own
watermark row in `ledger_watermark` (processed_until). Partitions advance independently,
so one slow or failing range doesn't hold the others back, and several workers can share
the work (`FOR UPDATE SKIP LOCKED`).

Windows: each step processes [processed_until, + window) once telemetry is complete up to
the window end (latest telemetry ts minus `--lateness`). The window's telemetry plus a
lookback (for each battery's previous sample and the "sitting full" clock) and the swap
log go through a fresh `LedgerEngine`. Only intervals that END inside the window are
booked, so every interval is booked by exactly one window.

Idempotent: a window's rows for the partition are deleted and re-inserted in the same
transaction that advances the watermark. Re-running any window gives the same rows.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from bg.common.config import Params, load_params, load_sim_config, settings
from bg.common.logging import kv, setup_logging
from bg.common.weather import Weather
from bg.ledger.attribution import BUCKETS, REASON_OWNER, REASONS, UNAVOIDABLE
from bg.ledger.engine import STATE_INDEX, IntervalBatch, LedgerEngine
from bg.ledger.scores import ScoreParams

log = logging.getLogger("bg.ledger")

LEDGER_COLUMNS = (
    "battery_id",
    "interval_start",
    "interval_end",
    "bucket",
    "owner_type",
    "owner_id",
    "reason_code",
    "wear_pct",
    "avoidable_pct",
    "rupees",
    "station_id",
    "driver_id",
    "km",
    "ambient_x_km",
    "soh_x_km",
    "n_intervals",
)
_REASON_CODES = (UNAVOIDABLE, *REASONS)  # row reason index 0 = unavoidable


def ledger_rows(
    ib: IntervalBatch,
    engine: LedgerEngine,
    window: tuple[datetime, datetime],
    sp: ScoreParams,
    policy_name: str,
) -> list[tuple[Any, ...]]:
    """Explode intervals into (unavoidable + one per non-zero reason) rows, then sum rows
    with the same key within the window."""
    if ib.n == 0:
        return []
    n_r = len(REASONS)
    # long format: one candidate row per (interval, reason slot)
    vals = np.concatenate([ib.unavoidable[:, None], ib.parts], axis=1)  # (n, 1+n_r)
    slot = np.broadcast_to(np.arange(1 + n_r), vals.shape)
    keep = (slot == 0) | (vals > 0)
    i_iv, i_slot = np.nonzero(keep)
    v = vals[keep]
    b = ib.battery[i_iv]
    bk = ib.bucket[i_iv]
    st = ib.station[i_iv]
    dr = ib.driver[i_iv]
    is_unav = i_slot == 0
    km = np.where(is_unav, ib.km[i_iv], 0.0)
    amb = km * ib.ambient_c[i_iv]
    soh = km * np.nan_to_num(ib.soh[i_iv])

    n_st = len(engine.stations.ids) + 1
    n_dr = len(engine.drivers.ids) + 1
    key = (((b * 3 + bk) * (1 + n_r) + i_slot) * n_st + (st + 1)) * n_dr + (dr + 1)
    uniq, inv = np.unique(key, return_inverse=True)
    sums = {
        name: np.bincount(inv, weights=w, minlength=uniq.size)
        for name, w in (("v", v), ("km", km), ("amb", amb), ("soh", soh))
    }
    count = np.bincount(inv, minlength=uniq.size)
    first = np.zeros(uniq.size, dtype=np.int64)
    first[inv[::-1]] = np.arange(inv.size)[::-1]  # an example row per key

    a, z = window
    rup = sp.rupees(sums["v"])
    rows = []
    for j in range(uniq.size):
        f = first[j]
        s_i, d_i, r_i = int(st[f]), int(dr[f]), int(i_slot[f])
        station = engine.stations.ids[s_i] if s_i >= 0 else None
        driver = engine.drivers.ids[d_i] if d_i >= 0 else None
        if r_i == 0:
            owner_type, owner_id = "environment", None
        else:
            owner_type = REASON_OWNER[r_i - 1]
            owner_id = {"driver": driver, "shop": station, "policy": policy_name}[owner_type]
        wear = float(sums["v"][j])
        rows.append(
            (
                engine.batteries.ids[int(b[f])],
                a,
                z,
                BUCKETS[int(bk[f])],
                owner_type,
                owner_id,
                _REASON_CODES[r_i],
                wear,
                0.0 if r_i == 0 else wear,
                float(rup[j]),
                station,
                driver,
                float(sums["km"][j]),
                float(sums["amb"][j]),
                float(sums["soh"][j]),
                int(count[j]),
            )
        )
    return rows


@dataclass
class Partition:
    partition_id: int
    lo: str
    hi: str
    processed_until: datetime


class LedgerWorker:
    def __init__(
        self,
        pool: Any,
        params: Params,
        ns: str = "default",
        n_partitions: int = 12,
        window_s: float = 3600.0,
        lookback_s: float = 3 * 3600.0,  # >= max(grace, residual window) + max gap
        holder_lookback_s: float = 3 * 86400.0,
        lateness_s: float = 600.0,
        battery_prefix: str = "",
        policy_name: str = "baseline",
    ):
        self.pool = pool
        self.params = params
        self.ns = ns
        self.n_partitions = n_partitions
        self.window = timedelta(seconds=window_s)
        self.lookback = timedelta(seconds=lookback_s)
        self.holder_lookback = timedelta(seconds=holder_lookback_s)
        self.lateness = timedelta(seconds=lateness_s)
        self.prefix = battery_prefix
        self.policy_name = policy_name
        self.sp = ScoreParams.from_params(params)
        cfg = load_sim_config()
        self.weather = Weather(params, cfg["world"]["timezone_offset_hours"])
        self.v_nom = float(params("ledger.reference.pack_nominal_v"))
        self._registry: dict[str, Any] | None = None
        self._fleet_rev = -1  # fleet_events count the registry was loaded at
        self.stats = {"windows": 0, "telemetry_rows": 0, "ledger_rows": 0, "seconds": 0.0}

    # ------------------------------------------------------------------ setup

    async def _load_registry(self) -> dict[str, Any]:
        # Reload when the fleet changed (packs commissioned or retired at runtime).
        rev = await self.pool.fetchval("SELECT count(*) FROM fleet_events")
        if self._registry is None or rev != self._fleet_rev:
            self._fleet_rev = rev
            async with self.pool.acquire() as c:
                bats = await c.fetch(
                    "SELECT battery_id, commissioned_at, nominal_kwh, retired_at FROM batteries "
                    "WHERE battery_id LIKE $1 ORDER BY battery_id",
                    self.prefix + "%",
                )
                drivers = await c.fetch("SELECT driver_id, segment FROM drivers")
            self._registry = {
                "battery_ids": [r["battery_id"] for r in bats],
                "commissioned": {r["battery_id"]: r["commissioned_at"].timestamp() for r in bats},
                "nominal_kwh": {r["battery_id"]: r["nominal_kwh"] for r in bats},
                "retired": {
                    r["battery_id"]: r["retired_at"].timestamp() for r in bats if r["retired_at"]
                },
                "segment": {r["driver_id"]: r["segment"] for r in drivers},
            }
        return self._registry

    async def ensure_partitions(self, start: datetime | None = None) -> list[Partition]:
        async with self.pool.acquire() as c:
            rows = await c.fetch(
                "SELECT partition_id, battery_lo, battery_hi, processed_until "
                "FROM ledger_watermark WHERE ns = $1 ORDER BY partition_id",
                self.ns,
            )
            if not rows:
                reg = await self._load_registry()
                ids = reg["battery_ids"]
                if not ids:
                    return []
                if start is None:
                    start = await c.fetchval("SELECT min(ts) FROM telemetry")
                    if start is None:
                        return []
                start = _floor(start, self.window)
                chunks = np.array_split(np.arange(len(ids)), min(self.n_partitions, len(ids)))
                await c.executemany(
                    "INSERT INTO ledger_watermark (ns, partition_id, battery_lo, battery_hi, "
                    "processed_until) VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING",
                    [(self.ns, i, ids[ch[0]], ids[ch[-1]], start) for i, ch in enumerate(chunks)],
                )
                return await self.ensure_partitions()
        parts = [Partition(r[0], r[1], r[2], r[3]) for r in rows]
        if parts:  # the last partition is open-ended: packs commissioned later land there
            parts[-1] = Partition(
                parts[-1].partition_id, parts[-1].lo, "\uffff", parts[-1].processed_until
            )
        return parts

    async def safe_until(self) -> datetime | None:
        """Telemetry is treated as complete up to the latest ts minus the allowed lateness."""
        latest = await self.pool.fetchval("SELECT max(ts) FROM telemetry")
        return None if latest is None else latest - self.lateness

    # ------------------------------------------------------------------ processing

    async def run_once(self, until: datetime | None = None) -> dict[str, Any]:
        """Advance every partition as far as is safe. Returns stats."""
        parts = await self.ensure_partitions()
        safe = until or await self.safe_until()
        if safe is None:
            return self.stats
        for p in parts:
            while True:
                async with self.pool.acquire() as c, c.transaction():
                    row = await c.fetchrow(
                        "SELECT processed_until FROM ledger_watermark WHERE ns = $1 AND "
                        "partition_id = $2 FOR UPDATE SKIP LOCKED",
                        self.ns,
                        p.partition_id,
                    )
                    if row is None:
                        break  # another worker owns this partition right now
                    a = row["processed_until"]
                    z = a + self.window
                    if z > safe:
                        break
                    await self._process_window(c, p, a, z)
        return self.stats

    async def reprocess(self, partition_id: int, a: datetime) -> None:
        """Re-run one window (used to prove idempotency); doesn't move the watermark."""
        parts = {p.partition_id: p for p in await self.ensure_partitions()}
        async with self.pool.acquire() as c, c.transaction():
            await self._process_window(c, parts[partition_id], a, a + self.window, advance=False)

    async def _process_window(
        self, c: Any, p: Partition, a: datetime, z: datetime, advance: bool = True
    ) -> None:
        t0 = time.monotonic()
        reg = await self._load_registry()
        retired = reg["retired"]
        ids = [
            b
            for b in reg["battery_ids"]
            if p.lo <= b <= p.hi and retired.get(b, float("inf")) > a.timestamp()
        ]
        engine = LedgerEngine(
            self.params,
            self.weather.ambient_at,
            ids,
            np.array([reg["commissioned"][b] for b in ids]),
            reg["segment"],
        )
        kwh = reg["nominal_kwh"][ids[0]] if ids else 2.56
        cap_ah = kwh * 1000.0 / self.v_nom

        swaps = await c.fetch(
            "SELECT battery_out_id, driver_id, ts FROM swaps WHERE ts >= $1 AND ts < $2 "
            "AND battery_out_id >= $3 AND battery_out_id <= $4",
            a - self.holder_lookback,
            z,
            p.lo,
            p.hi,
        )
        if swaps:
            engine.on_handouts(
                [r[0] for r in swaps],
                [r[1] for r in swaps],
                np.array([r[2].timestamp() for r in swaps]),
            )
        tel = await c.fetch(
            "SELECT battery_id, ts, soc_pct, temp_c, state, station_id, odometer_km, "
            "bms_soh_pct FROM telemetry WHERE battery_id >= $1 AND battery_id <= $2 "
            "AND ts >= $3 AND ts < $4 ORDER BY ts",
            p.lo,
            p.hi,
            a - self.lookback,
            z,
        )
        rows: list[tuple[Any, ...]] = []
        if tel:
            cols = _columns(engine, tel)
            ts = cols["ts"]
            cuts = np.nonzero(np.diff(ts))[0] + 1
            emit_from = a.timestamp()
            bounds = np.concatenate([[0], cuts, [ts.size]])
            batches = []
            for i, j in zip(bounds[:-1], bounds[1:], strict=True):
                sl = {k: v[i:j] for k, v in cols.items()}
                ib = engine.process(**sl, cap_ah=cap_ah, emit_from=emit_from)
                if ib.n:
                    batches.append(ib)
            if batches:
                rows = ledger_rows(_concat(batches), engine, (a, z), self.sp, self.policy_name)

        await c.execute(
            "DELETE FROM wear_ledger WHERE battery_id >= $1 AND battery_id <= $2 "
            "AND interval_start >= $3 AND interval_start < $4",
            p.lo,
            p.hi,
            a,
            z,
        )
        if rows:
            await c.copy_records_to_table("wear_ledger", records=rows, columns=LEDGER_COLUMNS)
        if advance:
            await c.execute(
                "UPDATE ledger_watermark SET processed_until = $3, updated_at = now() "
                "WHERE ns = $1 AND partition_id = $2",
                self.ns,
                p.partition_id,
                z,
            )
        self.stats["windows"] += 1
        self.stats["telemetry_rows"] += len(tel)
        self.stats["ledger_rows"] += len(rows)
        self.stats["seconds"] += time.monotonic() - t0


def _floor(ts: datetime, step: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    n = (ts - epoch) // step
    return epoch + n * step


def _columns(engine: LedgerEngine, rows: list[Any]) -> dict[str, np.ndarray]:
    bidx = engine.batteries.index
    n = len(rows)
    return {
        "b": np.fromiter((bidx[r[0]] for r in rows), np.int64, n),
        "ts": np.fromiter((r[1].timestamp() for r in rows), float, n),
        "soc": np.fromiter((r[2] for r in rows), float, n),
        "temp": np.fromiter((r[3] for r in rows), float, n),
        "state": np.fromiter((STATE_INDEX[r[4]] for r in rows), np.int64, n),
        "station": engine.stations.many([r[5] for r in rows]),
        "odo": np.fromiter((np.nan if r[6] is None else r[6] for r in rows), float, n),
        "soh": np.fromiter((r[7] for r in rows), float, n),
    }


def _concat(batches: list[IntervalBatch]) -> IntervalBatch:
    if len(batches) == 1:
        return batches[0]
    fields = IntervalBatch.__dataclass_fields__
    return IntervalBatch(**{f: np.concatenate([getattr(x, f) for x in batches]) for f in fields})


async def amain(args: argparse.Namespace) -> None:
    import asyncpg

    cfg = settings()
    pool = await asyncpg.create_pool(cfg.pg_dsn, min_size=1, max_size=4)
    worker = LedgerWorker(
        pool,
        load_params(),
        ns=args.ns,
        n_partitions=args.partitions,
        window_s=args.window,
        lateness_s=args.lateness,
        battery_prefix=args.prefix,
    )
    import redis.asyncio as aioredis

    r = aioredis.from_url(cfg.redis_url, decode_responses=True)
    try:
        if args.start:
            await worker.ensure_partitions(datetime.fromisoformat(args.start))
        while True:
            t0 = time.monotonic()
            until = datetime.fromisoformat(args.until) if args.until else None
            before = dict(worker.stats)
            await worker.run_once(until)
            done = {k: worker.stats[k] - before[k] for k in worker.stats}
            wall = time.monotonic() - t0
            log.info(
                "pass %s",
                kv(
                    windows=done["windows"],
                    telemetry_rows=done["telemetry_rows"],
                    ledger_rows=done["ledger_rows"],
                    wall_s=round(wall, 2),
                    rows_per_s=round(done["telemetry_rows"] / wall) if wall else 0,
                ),
            )
            lag = await pool.fetchval("SELECT extract(epoch FROM max(ts)) FROM telemetry")
            mark = await pool.fetchval(
                "SELECT extract(epoch FROM min(processed_until)) FROM ledger_watermark "
                "WHERE ns = $1",
                args.ns,
            )
            await r.hset(  # heartbeat + lag for /v1/stats/live and the compose healthcheck
                f"ledger:stats:{args.ns}",
                mapping={
                    "windows": done["windows"],
                    "rows_per_s": round(done["telemetry_rows"] / wall) if wall else 0,
                    "lag_s": round(float(lag) - float(mark), 1) if lag and mark else -1,
                    "updated_at": time.time(),
                },
            )
            await r.expire(f"ledger:stats:{args.ns}", int(args.poll * 3) + 30)
            if args.once:
                break
            await asyncio.sleep(args.poll)
    finally:
        await pool.close()
        await r.aclose()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--ns", default="default")
    ap.add_argument("--partitions", type=int, default=12)
    ap.add_argument("--window", type=float, default=3600.0, help="window length, s")
    ap.add_argument("--lateness", type=float, default=600.0, help="allowed lateness, s")
    ap.add_argument("--prefix", default="", help="only batteries whose id starts with this")
    ap.add_argument("--start", default=None, help="ISO time to start new partitions at")
    ap.add_argument("--until", default=None, help="ISO time: process up to here (not 'safe')")
    ap.add_argument("--poll", type=float, default=30.0)
    a = ap.parse_args()
    setup_logging(settings().log_level)
    asyncio.run(amain(a))


if __name__ == "__main__":
    main()
