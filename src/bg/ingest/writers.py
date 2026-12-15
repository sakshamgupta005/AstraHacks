"""Batch writers: TimescaleDB (COPY + ON CONFLICT dedupe) and Redis live state."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import numpy as np

from bg.common.schemas import (
    AT_STATION_STATES,
    BatteryState,
    BatteryTelemetry,
    ChargeSession,
    SwapEvent,
)

TELEMETRY_COLUMNS = (
    "battery_id",
    "ts",
    "soc_pct",
    "voltage_v",
    "current_a",
    "temp_c",
    "bms_soh_pct",
    "cycle_count",
    "state",
    "station_id",
    "vehicle_id",
    "lat",
    "lon",
    "odometer_km",
    "schema_version",
)
SWAP_COLUMNS = (
    "swap_id",
    "ts",
    "station_id",
    "driver_id",
    "battery_in_id",
    "soc_in",
    "temp_in",
    "battery_out_id",
    "soc_out",
    "schema_version",
)
SESSION_COLUMNS = (
    "session_id",
    "battery_id",
    "station_id",
    "charger_id",
    "start_ts",
    "end_ts",
    "start_soc",
    "end_soc",
    "start_temp_c",
    "max_temp_c",
    "energy_kwh",
    "avg_c_rate",
    "schema_version",
)


def dedupe_telemetry(records: Sequence[BatteryTelemetry]) -> list[BatteryTelemetry]:
    """Drop in-batch duplicates on (battery_id, ts), keeping the first; preserves order.

    The DB primary key catches duplicates across batches; this keeps a batch from
    conflicting with itself and avoids double Redis updates.
    """
    seen: set[tuple[str, datetime]] = set()
    out: list[BatteryTelemetry] = []
    for r in records:
        key = (r.battery_id, r.ts)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def telemetry_row(r: BatteryTelemetry) -> tuple[Any, ...]:
    return (
        r.battery_id,
        r.ts,
        r.soc_pct,
        r.voltage_v,
        r.current_a,
        r.temp_c,
        r.bms_soh_pct,
        r.cycle_count,
        r.state.value,
        r.station_id,
        r.vehicle_id,
        r.lat,
        r.lon,
        r.odometer_km,
        r.schema_version,
    )


async def _copy_upsert(
    pool: Any, table: str, columns: Sequence[str], conflict: str, rows: list[tuple[Any, ...]]
) -> int:
    """COPY rows into a temp staging table, then INSERT ... ON CONFLICT DO NOTHING.

    Returns the number of rows actually inserted (duplicates are skipped).
    """
    if not rows:
        return 0
    stage = f"{table}_stage"
    cols = ", ".join(columns)
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            f"CREATE TEMP TABLE IF NOT EXISTS {stage} "
            f"(LIKE {table} INCLUDING DEFAULTS) ON COMMIT DELETE ROWS"
        )
        await conn.copy_records_to_table(stage, records=rows, columns=list(columns))
        status = await conn.execute(
            f"INSERT INTO {table} ({cols}) SELECT {cols} FROM {stage} "
            f"ON CONFLICT ({conflict}) DO NOTHING"
        )
    return int(status.split()[-1])


async def write_telemetry(pool: Any, records: Sequence[BatteryTelemetry]) -> int:
    rows = [telemetry_row(r) for r in records]
    return await _copy_upsert(pool, "telemetry", TELEMETRY_COLUMNS, "battery_id, ts", rows)


async def write_swaps(pool: Any, records: Sequence[SwapEvent]) -> int:
    rows = [tuple(getattr(r, c) for c in SWAP_COLUMNS) for r in records]
    return await _copy_upsert(pool, "swaps", SWAP_COLUMNS, "swap_id", rows)


async def write_charge_sessions(pool: Any, records: Sequence[ChargeSession]) -> int:
    rows = [tuple(getattr(r, c) for c in SESSION_COLUMNS) for r in records]
    return await _copy_upsert(pool, "charge_sessions", SESSION_COLUMNS, "session_id", rows)


def live_fields(r: BatteryTelemetry) -> dict[str, str]:
    """Flat string mapping for the `battery:{id}` hash (Redis has no nulls: use "")."""
    out: dict[str, str] = {}
    for k, v in r.model_dump(mode="json").items():
        out[k] = "" if v is None else str(v)
    return out


class RedisLiveWriter:
    """Maintains `battery:{id}` hashes, `station:{id}:shelf` sorted sets (score = SoC) and
    `district:{name}:batteries` sets (point-in-polygon on the reading's lat/lon; Day 4 map).

    Caches each battery's last station and timestamp in memory so a pack that leaves a
    station is removed from that station's set, and stale (older) readings are ignored.
    Unknown batteries (after a restart or rebalance) are looked up in Redis first.
    """

    def __init__(self, redis: Any):
        self.redis = redis
        self.last_station: dict[str, str | None] = {}
        self.last_ts: dict[str, datetime] = {}
        self.last_district: dict[str, str] = {}
        from bg.geo.districts import load

        self.districts = load()

    async def _warm(self, battery_ids: set[str]) -> None:
        missing = [b for b in battery_ids if b not in self.last_station]
        if not missing:
            return
        pipe = self.redis.pipeline(transaction=False)
        for b in missing:
            pipe.hmget(f"battery:{b}", "station_id", "state", "ts", "district")
        for b, (stn, state, ts, dist) in zip(missing, await pipe.execute(), strict=True):
            if dist:
                self.last_district[b] = _s(dist)
            stn = _s(stn)
            at_station = _s(state) in AT_STATION_STATES
            self.last_station[b] = stn if (stn and at_station) else None
            if ts:
                self.last_ts[b] = datetime.fromisoformat(_s(ts).replace("Z", "+00:00"))

    async def write(self, records: Sequence[BatteryTelemetry]) -> int:
        await self._warm({r.battery_id for r in records})
        pipe = self.redis.pipeline(transaction=False)
        applied = 0
        has = [r.lat is not None and r.lon is not None for r in records]
        lat = np.array([r.lat if h else np.nan for r, h in zip(records, has, strict=True)])
        lon = np.array([r.lon if h else np.nan for r, h in zip(records, has, strict=True)])
        d_idx = self.districts.lookup(lat, lon) if records else []
        for r, di in zip(records, d_idx, strict=True):
            b = r.battery_id
            prev_ts = self.last_ts.get(b)
            if prev_ts is not None and r.ts <= prev_ts:
                continue  # stale or duplicate reading
            if r.state == BatteryState.RETIRED:  # off every live view; history stays in PG
                if self.last_station.get(b):
                    pipe.zrem(f"station:{self.last_station[b]}:shelf", b)
                if self.last_district.get(b):
                    pipe.srem(f"district:{self.last_district.pop(b)}:batteries", b)
                pipe.delete(f"battery:{b}")
                self.last_station[b] = None
                self.last_ts[b] = r.ts
                applied += 1
                continue
            pipe.hset(f"battery:{b}", mapping=live_fields(r))
            new_stn = r.station_id if r.state in AT_STATION_STATES else None
            old_stn = self.last_station.get(b)
            if old_stn and old_stn != new_stn:
                pipe.zrem(f"station:{old_stn}:shelf", b)
            if new_stn:
                pipe.zadd(f"station:{new_stn}:shelf", {b: r.soc_pct})
            if di >= 0:
                dist = self.districts.names[di]
                old = self.last_district.get(b)
                if old != dist:
                    if old:
                        pipe.srem(f"district:{old}:batteries", b)
                    pipe.sadd(f"district:{dist}:batteries", b)
                    pipe.hset(f"battery:{b}", mapping={"district": dist})
                    self.last_district[b] = dist
            elif new_stn and self.last_district.get(b):  # docked: off the district map
                pipe.srem(f"district:{self.last_district.pop(b)}:batteries", b)
                pipe.hdel(f"battery:{b}", "district")
            self.last_station[b] = new_stn
            self.last_ts[b] = r.ts
            applied += 1
        if applied:
            await pipe.execute()
        return applied


def _s(v: Any) -> str:
    if v is None:
        return ""
    return v.decode() if isinstance(v, bytes) else str(v)
