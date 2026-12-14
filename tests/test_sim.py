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


# ------------------------------------------------------------------ opening hours (Day 3)


def _night_world(sim_cfg, params, policy):
    from datetime import timedelta

    from tests.conftest import START

    start = START + timedelta(hours=13)  # 21:00 IST, one hour before closing
    return World(sim_cfg, params, policy, start, n_batteries=2000, seed=7)


def test_closed_station_no_swaps_no_staff_plugging(sim_cfg, params):
    from datetime import timedelta

    w = _night_world(sim_cfg, params, BaselinePolicy(params))
    w.now += timedelta(hours=2)  # 23:00 IST
    reg = ~w.is24
    assert w.is24.any() and not w.open_mask()[reg].any() and w.open_mask()[w.is24].all()
    w.soc[w.driver_batt] = 1.0  # everyone wants a swap
    waiting_closed = sum(len(w.inventory.waiting[s]) for s in np.nonzero(reg)[0])
    ev = w.step(60.0)
    # whoever swapped did it at a 24-hour station
    assert all(w.is24[w.station_ids.index(x["station_id"])] for x in ev.swaps)
    assert w.counters.after_hours_24h_swaps > 0
    # nobody plugs packs in at closed stations
    assert sum(len(w.inventory.waiting[s]) for s in np.nonzero(reg)[0]) >= waiting_closed


def test_no_open_station_ends_the_shift_and_is_counted(sim_cfg, params):
    from datetime import timedelta

    w = _night_world(sim_cfg, params, BaselinePolicy(params))
    w.now += timedelta(hours=2)
    w.is24[:] = False
    w.nearest_24h[:] = -1
    w.open_h[:], w.close_h[:] = 8.0, 22.0
    w.soc[w.driver_batt] = 1.0
    on_duty = int(w._on_duty().sum())
    ev = w.step(60.0)
    assert ev.swaps == [] and w.counters.stranded == 0
    assert w.counters.blocked_by_closure == on_duty > 0
    assert not w._on_duty().any()  # they ended their shift


def _seed_history(pol, w, per_hour_by_hod):
    """Give the scheduler's forecaster 3 days of swap history: per_hour_by_hod (24,)."""
    pol._setup(w)
    counts = np.tile(np.asarray(per_hour_by_hod, float), (w.stations.n, 1))
    pol.fc.days = [counts.copy() for _ in range(3)]
    pol.fc.day = pol._local_day(w, w.now)


def test_latest_starts_chains_on_shared_chargers():
    from bg.sim.policies.scheduler import latest_starts

    # 3 packs of 2 h each due at t=10 h on 1 charger: they must chain 4-6, 6-8, 8-10 h
    st = latest_starts([7200.0] * 3, [36000.0] * 3, 1)
    assert sorted(st) == [14400.0, 21600.0, 28800.0]
    # 2 chargers: two end at 10 h, the third ends at 8 h on one of them
    assert sorted(latest_starts([7200.0] * 3, [36000.0] * 3, 2)) == [21600.0, 28800.0, 28800.0]


def test_scheduler_charges_overnight_just_in_time(sim_cfg, params):
    """21:00 -> 08:00 IST with a learned morning demand. Packs sit full overnight far less
    under the scheduler, and it still has the morning's need full at opening."""
    from bg.sim.policies.scheduler import OvernightScheduler

    full = params("charging.full_soc_pct")
    hod = np.zeros(24)
    hod[8:22] = 3.0  # 3 swaps/h per station while open
    res = {}
    for pol in (BaselinePolicy(params), OvernightScheduler(params)):
        w = _night_world(sim_cfg, params, pol)
        if pol.name == "scheduler":
            _seed_history(pol, w, hod)
        full_hours, full_at_close = 0.0, None
        reg = ~w.is24
        for _ in range(11 * 60):
            w.step(60.0)
            if not w.open_mask()[reg].any():
                f = (w.station >= 0) & (w.soc >= full) & reg[np.maximum(w.station, 0)]
                if full_at_close is None:
                    full_at_close = f.copy()
                full_hours += float((f & ~full_at_close).sum()) / 60.0
        ready = np.array([len(r) for r in w.inventory.ready])[reg]
        res[pol.name] = (full_hours, ready)
    (fh_b, _), (fh_s, ready_s) = res["baseline"], res["scheduler"]
    assert fh_s < 0.5 * fh_b
    # first hours after opening: 3/h for the lookahead, plus spares -> at least the spares
    assert np.all(ready_s >= int(params("scheduler.spare_packs")))


def test_spare_buffer_is_a_hard_floor(small_world, params):
    """No demand forecast at all: the scheduler still keeps `spare_packs` full or charging
    at every station where a charger and a waiting pack are free."""
    from bg.sim.policies.scheduler import OvernightScheduler

    w, pol = small_world, OvernightScheduler(params)
    w.policy = pol
    _seed_history(pol, w, np.zeros(24))
    inv = w.inventory
    for s in range(w.stations.n):  # full packs back to 30 % and waiting
        for b in list(inv.ready[s]):
            w.soc[b] = 30.0
        inv.waiting[s].update(inv.ready[s])
        inv.ready[s].clear()
    cmds = pol.plan_charging(w, w.now)
    per = np.bincount([int(w.station[c.battery]) for c in cmds], minlength=w.stations.n)
    spare = int(params("scheduler.spare_packs"))
    for s in range(w.stations.n):
        can = min(len(inv.free_chargers[s]) + per[s], len(inv.waiting[s]) + per[s])
        assert per[s] + len(inv.charging[s]) >= min(spare, can)


def test_rush_beyond_charger_capacity_starts_charging_early(small_world, params):
    """A rush 3-5 h ahead, bigger than the chargers can turn round in 3 h: the plan starts
    the charging chain now (not just the spare packs)."""
    from bg.sim.policies.scheduler import OvernightScheduler

    w, pol = small_world, OvernightScheduler(params)
    w.policy = pol
    h = int(w.local_hour(w.now))
    hod = np.zeros(24)
    hod[(h + 3) % 24] = hod[(h + 4) % 24] = 60.0
    w.open_h[:], w.close_h[:] = 0.0, 24.0  # all open
    _seed_history(pol, w, hod)
    inv = w.inventory
    for s in range(w.stations.n):  # full packs back to 30 % and waiting
        for b in list(inv.ready[s]):
            w.soc[b] = 30.0
        inv.waiting[s].update(inv.ready[s])
        inv.ready[s].clear()
    cmds = pol.plan_charging(w, w.now)
    per = np.bincount([int(w.station[c.battery]) for c in cmds], minlength=w.stations.n)
    assert per.sum() > int(params("scheduler.spare_packs")) * w.stations.n


def test_advisory_mode_zero_compliance_is_the_baseline(small_world, params):
    from bg.sim.policies.scheduler import OvernightScheduler

    w = small_world
    pol = OvernightScheduler(params, compliance=0.0)
    assert pol.name == "advisory0"
    _seed_history(pol, w, np.zeros(24))  # the advice: charge (almost) nothing
    base = BaselinePolicy(params).plan_charging(w, w.now)
    assert sorted(c.battery for c in pol.plan_charging(w, w.now)) == sorted(c.battery for c in base)
