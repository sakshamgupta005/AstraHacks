"""Dynamic fleet: 500 packs commissioned and 200 retired during a 2k x 2 d scheduler run.

Shelves (station inventory), charging plans, telemetry and the live Redis view must all
count the new packs at once and never the retired ones; retired packs keep their history.
"""

from __future__ import annotations

import asyncio

import numpy as np

from bg.common.schemas import BatteryTelemetry
from bg.fleet import registry
from bg.ingest.writers import RedisLiveWriter
from bg.sim import fleet
from bg.sim.policies.scheduler import OvernightScheduler
from bg.sim.world import S_VEHICLE, World
from tests.conftest import START
from tests.test_ingest import FakeRedis


def _inventory(world: World) -> set[int]:
    inv = world.inventory
    out: set[int] = set()
    for s in range(world.stations.n):
        out |= set(inv.waiting[s]) | set(inv.charging[s]) | set(inv.ready[s])
    return out


async def test_commission_500_retire_200_during_run(sim_cfg, params):
    w = World(sim_cfg, params, OvernightScheduler(params), START, n_batteries=2000, seed=7)
    r = FakeRedis()
    live = RedisLiveWriter(r)
    planned: set[int] = set()
    orig = w.start_charging

    def spy(b, c, t):
        planned.add(int(b))
        return orig(b, c, t)

    w.start_charging = spy
    el, n0 = 0.0, w.n
    retired: list[int] = []
    for step in range(2 * 24 * 60):  # 2 days, 1-minute ticks
        if step == 6 * 60:  # day 1, +6 h: 500 new packs over 10 stations
            for s in range(10):
                fleet.commission(w, s, 50)
        if step == 12 * 60:  # +12 h: retire 200 (shelf ones now, on-vehicle ones on return)
            for b in range(200):
                fleet.retire(w, b * 7, "test")
                retired.append(b * 7)
        w.step(60.0)
        due = w.due_for_report(el, el + 60.0, 300.0)
        el += 60.0
        await live.write([BatteryTelemetry(**x) for x in w.telemetry(due)])

    assert w.n == n0 + 500 and len(w.battery_ids) == w.n == w.truth.tau.size
    gone = set(np.nonzero(~w.active)[0].tolist())
    flagged = set(np.nonzero(w.pull_flag)[0].tolist())
    assert gone | flagged == set(retired)  # every one retired or still out on a vehicle
    assert len(gone) >= 150
    assert all(w.state[b] == S_VEHICLE for b in flagged)

    on_shelves = _inventory(w)
    assert not on_shelves & gone
    assert on_shelves | set(np.nonzero(w.state == S_VEHICLE)[0].tolist()) == set(
        np.nonzero(w.active)[0].tolist()
    )
    assert any(b >= n0 for b in planned)  # the scheduler charged new packs
    assert (
        sum(b >= n0 for b in on_shelves) + sum(w.state[b] == S_VEHICLE for b in range(n0, w.n))
        == 500
    )

    live_ids = {k.split(":", 1)[1] for k in r.store if k.startswith("battery:")}
    shelf_ids = set().union(
        *(v.keys() for k, v in r.store.items() if k.startswith("station:") and k.endswith(":shelf"))
    )
    gone_ids = {w.battery_ids[b] for b in gone}
    assert not live_ids & gone_ids and not shelf_ids & gone_ids
    assert {w.battery_ids[b] for b in range(n0, w.n)} <= live_ids
    assert len(live_ids) == int(w.active.sum())
    # history kept: retired packs still carry their accrued truth, which stopped growing
    lost = w.truth.total_loss[list(gone)]
    assert (lost > 0).all()


class _CounterRedis:
    """set(nx) / incrby with an await between read and write, like a real round trip."""

    def __init__(self):
        self.kv: dict[str, int] = {}

    async def set(self, k, v, nx=False):
        await asyncio.sleep(0)
        if not (nx and k in self.kv):
            self.kv[k] = int(v)

    async def incrby(self, k, n):
        await asyncio.sleep(0)
        self.kv[k] = self.kv.get(k, 0) + n
        return self.kv[k]


async def test_sim_and_api_ids_never_collide(sim_cfg, params):
    w = World(sim_cfg, params, OvernightScheduler(params), START, n_batteries=2000, seed=7)
    r = _CounterRedis()

    async def api(k):
        ids = await registry.allocate(r, None, k)
        registry.apply(
            w, {"kind": "commission", "station_id": w.station_ids[1], "battery_ids": ids}, fleet
        )

    async def sim(k):
        await asyncio.sleep(0)
        fleet.commission(w, 2, k)

    await asyncio.gather(*(api(7) for _ in range(20)), *(sim(5) for _ in range(20)))
    assert w.n == 2000 + 20 * 7 + 20 * 5
    assert len(set(w.battery_ids)) == w.n
    # after a Redis wipe the counter restarts above what Postgres already holds
    top = max(b for b in w.battery_ids if b.startswith(registry.API_PREFIX))
    again = await registry.allocate(_CounterRedis(), top, 3)
    assert not set(again) & set(w.battery_ids)
