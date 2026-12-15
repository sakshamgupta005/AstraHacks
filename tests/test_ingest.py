"""Ingest dedupe, parsing, and Redis live-state logic (with an in-memory Redis fake)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import orjson

from bg.common.schemas import BatteryTelemetry
from bg.ingest.consumer import parse_batch
from bg.ingest.writers import RedisLiveWriter, dedupe_telemetry, telemetry_row

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)


def tel(
    bid: str,
    ts: datetime,
    state: str = "ON_SHELF",
    station: str | None = "STN0001",
    soc: float = 50.0,
) -> BatteryTelemetry:
    on_vehicle = state == "ON_VEHICLE"
    return BatteryTelemetry(
        battery_id=bid,
        ts=ts,
        soc_pct=soc,
        voltage_v=52.0,
        current_a=0.0,
        temp_c=30.0,
        bms_soh_pct=95.0,
        cycle_count=10,
        state=state,
        station_id=None if on_vehicle else station,
        vehicle_id="VEH000001" if on_vehicle else None,
        lat=28.6 if on_vehicle else None,
        lon=77.2 if on_vehicle else None,
        nominal_kwh=2.56,
    )


def test_dedupe_drops_same_battery_and_ts_keeps_order():
    a1 = tel("BAT1", T0)
    a1_dup = tel("BAT1", T0, soc=99.0)
    a2 = tel("BAT1", T0 + timedelta(seconds=30))
    b1 = tel("BAT2", T0)
    out = dedupe_telemetry([a1, b1, a1_dup, a2, b1])
    assert out == [a1, b1, a2]
    assert out[0].soc_pct == 50.0  # first occurrence wins


def test_telemetry_row_matches_columns():
    from bg.ingest.writers import TELEMETRY_COLUMNS

    row = telemetry_row(tel("BAT1", T0))
    assert len(row) == len(TELEMETRY_COLUMNS)
    assert row[0] == "BAT1" and row[8] == "ON_SHELF"


def test_parse_batch_skips_invalid():
    good = tel("BAT1", T0).model_dump_json().encode()
    bad_json = b"{not json"
    bad_value = orjson.dumps({**orjson.loads(good), "soc_pct": 150})
    recs, bad = parse_batch(BatteryTelemetry, [good, bad_json, bad_value, good])
    assert len(recs) == 2 and bad == 2


class FakePipe:
    def __init__(self, store: dict):
        self.store, self.ops = store, []

    def hset(self, key, mapping):
        self.ops.append(("hset", key, mapping))

    def hmget(self, key, *fields):
        self.ops.append(("hmget", key, fields))

    def zadd(self, key, mapping):
        self.ops.append(("zadd", key, mapping))

    def zrem(self, key, member):
        self.ops.append(("zrem", key, member))

    def sadd(self, key, member):
        self.ops.append(("sadd", key, member))

    def srem(self, key, member):
        self.ops.append(("srem", key, member))

    def hdel(self, key, field):
        self.ops.append(("srem", key, field))  # same effect on the fake store

    def delete(self, key):
        self.ops.append(("delete", key, None))

    async def execute(self):
        out = []
        for op, key, arg in self.ops:
            if op == "hset":
                self.store.setdefault(key, {}).update(arg)
                out.append(1)
            elif op == "hmget":
                h = self.store.get(key, {})
                out.append([h.get(f) for f in arg])
            elif op == "zadd":
                self.store.setdefault(key, {}).update(arg)
                out.append(1)
            elif op == "zrem":
                self.store.get(key, {}).pop(arg, None)
                out.append(1)
            elif op == "sadd":
                self.store.setdefault(key, {})[arg] = 1
                out.append(1)
            elif op == "srem":
                self.store.get(key, {}).pop(arg, None)
                out.append(1)
            elif op == "delete":
                self.store.pop(key, None)
                out.append(1)
        self.ops = []
        return out


class FakeRedis:
    def __init__(self):
        self.store: dict = {}

    def pipeline(self, transaction=False):
        return FakePipe(self.store)


async def test_live_writer_moves_pack_between_station_sets():
    r = FakeRedis()
    w = RedisLiveWriter(r)
    await w.write([tel("BAT1", T0, station="STN0001", soc=40.0)])
    assert r.store["station:STN0001:shelf"] == {"BAT1": 40.0}
    # Handed out -> on vehicle -> removed from the station set
    await w.write([tel("BAT1", T0 + timedelta(seconds=30), state="ON_VEHICLE")])
    assert "BAT1" not in r.store["station:STN0001:shelf"]
    assert r.store["battery:BAT1"]["state"] == "ON_VEHICLE"
    assert r.store["battery:BAT1"]["station_id"] == ""
    # Returned at another station
    await w.write([tel("BAT1", T0 + timedelta(seconds=60), station="STN0002", soc=15.0)])
    assert r.store["station:STN0002:shelf"] == {"BAT1": 15.0}


async def test_live_writer_ignores_stale_and_duplicate_readings():
    r = FakeRedis()
    w = RedisLiveWriter(r)
    await w.write([tel("BAT1", T0 + timedelta(seconds=60), soc=80.0)])
    n = await w.write([tel("BAT1", T0, soc=10.0), tel("BAT1", T0 + timedelta(seconds=60))])
    assert n == 0
    assert r.store["battery:BAT1"]["soc_pct"] == "80.0"


async def test_live_writer_recovers_last_station_after_restart():
    r = FakeRedis()
    await RedisLiveWriter(r).write([tel("BAT1", T0, station="STN0001")])
    fresh = RedisLiveWriter(r)  # new worker, empty cache
    await fresh.write([tel("BAT1", T0 + timedelta(seconds=30), station="STN0009")])
    assert "BAT1" not in r.store["station:STN0001:shelf"]
    assert "BAT1" in r.store["station:STN0009:shelf"]
