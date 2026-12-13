"""Baseline policy and world behaviour."""

from __future__ import annotations

import numpy as np

from bg.common.schemas import BatteryTelemetry, ChargeSession, SwapEvent
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.world import S_CHARGING, S_SHELF, S_VEHICLE, World
from tests.conftest import START


def _station_with_packs(w: World) -> int:
    return int(np.argmax([w.inventory.stock(s) for s in range(w.stations.n)]))


def test_baseline_hands_out_oldest_full_pack(small_world):
    w = small_world
    s = _station_with_packs(w)
    inv = w.inventory
    ready = list(inv.ready[s])
    assert len(ready) >= 2
    w.soc[ready[0]] = 99.0
    w.soc[ready[1]] = 100.0
    assert w.policy.pick_handout(w, s) == ready[0]  # FIFO, not highest SoC


def test_baseline_partial_when_nothing_full(small_world):
    w = small_world
    s = _station_with_packs(w)
    inv = w.inventory
    for b in list(inv.ready[s]):
        del inv.ready[s][b]
        inv.waiting[s][b] = None
    packs = list(inv.waiting[s])
    w.soc[packs] = 40.0
    w.soc[packs[3]] = 70.0
    assert w.policy.pick_handout(w, s) == packs[3]


def test_baseline_returns_none_for_empty_station(small_world):
    w = small_world
    s = 0
    for group in (w.inventory.waiting, w.inventory.charging, w.inventory.ready):
        group[s].clear()
    assert w.policy.pick_handout(w, s) is None


def test_baseline_charges_immediately_to_100_within_charger_limit(small_world, params):
    w = small_world
    w.step(1.0)  # policy runs at the end of each tick
    inv = w.inventory
    for s in range(w.stations.n):
        n_chg = int(w.stations.n_chargers[s])
        assert len(inv.charging[s]) <= n_chg
        if inv.waiting[s]:
            assert len(inv.charging[s]) == n_chg  # only wait when every charger is busy
    charging = np.nonzero(w.state == S_CHARGING)[0]
    assert charging.size > 0
    assert np.all(w.chg_target[charging] == params("charging.baseline_target_soc_pct"))
    assert np.all(w.chg_c_rate[charging] == params("charging.default_c_rate"))


def test_world_invariants_over_a_simulated_day(small_world):
    w = small_world
    events_swaps, events_sessions = [], []
    for _ in range(24 * 60):  # one day in 60 s ticks
        ev = w.step(60.0)
        events_swaps += ev.swaps
        events_sessions += ev.sessions
        assert np.all((w.soc >= 0) & (w.soc <= 100))
    # Each driver has exactly one pack on the vehicle; vehicle packs have no station.
    on_vehicle = np.nonzero(w.state == S_VEHICLE)[0]
    assert on_vehicle.size == w.drivers.n
    assert np.all(w.station[on_vehicle] == -1)
    assert sorted(w.driver_batt.tolist()) == sorted(on_vehicle.tolist())
    # Packs at stations are tracked in exactly one inventory group.
    at_station = np.nonzero(w.state != S_VEHICLE)[0]
    tracked = sum(w.inventory.stock(s) for s in range(w.stations.n))
    assert tracked == at_station.size
    # Swaps happen and messages satisfy the contracts.
    assert len(events_swaps) > w.drivers.n  # > 1 swap per driver per day
    for m in events_swaps[:200]:
        SwapEvent.model_validate(m)
    for m in events_sessions[:200]:
        ChargeSession.model_validate(m)
    # Failed swap attempts (no useful pack at home or nearest station) stay rare.
    assert w.counters.stranded <= 0.02 * len(events_swaps)


def test_telemetry_messages_validate(small_world):
    w = small_world
    w.step(30.0)
    recs = w.telemetry(np.arange(w.n))
    assert len(recs) == w.n
    states = set()
    for r in recs:
        t = BatteryTelemetry.model_validate(r)
        states.add(t.state)
    assert {"ON_VEHICLE", "CHARGING"} <= {s.value for s in states}


def test_report_phases_spread_load_evenly(small_world):
    w = small_world
    counts = [w.due_for_report(t, t + 1, 30).size for t in range(30)]
    assert sum(counts) == w.n  # every battery once per interval
    assert max(counts) - min(counts) <= 1


def test_determinism(sim_cfg, params):
    def run() -> tuple:
        w = World(sim_cfg, params, BaselinePolicy(params), START, n_batteries=1500, seed=11)
        swaps = []
        for _ in range(300):
            swaps += w.step(60.0).swaps
        return w.soc.copy(), [s["swap_id"] + s["battery_out_id"] for s in swaps]

    a, b = run(), run()
    assert np.array_equal(a[0], b[0])
    assert a[1] == b[1]


def test_shelf_heat_matters_for_truth(small_world):
    """Full packs on a hot shelf accumulate shelf-bucket calendar wear."""
    w = small_world
    for _ in range(60):
        w.step(60.0)
    shelf = np.nonzero(w.state == S_SHELF)[0]
    assert w.truth.cal_by_bucket[2, shelf].sum() > 0
