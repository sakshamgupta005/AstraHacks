"""Lane A scenario-MPC: a hand-checkable case and the knobs file."""

import numpy as np
import pytest

from bg.brain.mpc.model import Knobs, StationState, baseline_finished, build, solve
from bg.brain.mpc.planner import default_knobs, demand_slots


def _starts(st, D, rush, **kw):
    k = Knobs(horizon_slots=D.shape[1], n_scenarios=D.shape[0], **kw)
    m, x = build(st, D, 1.0, rush, k)
    sol, _ = solve(m, k)
    assert sol is not None
    return {key: round(sol[v]) for key, v in x.items() if round(sol[v])}, float(np.dot(m.c, sol))


def test_hand_case_just_in_time():
    # 1 charger, nothing full, one waiting pack that needs 2 slots; one driver at slot 3 in
    # every scenario. Starting at slot 1 makes it full exactly at slot 3: no hold, no
    # stockout, cost 0. Starting now (slot 0) would hold it full for 1 slot (cost 1).
    st = StationState(1, 0, [], [2], [7], return_slots=9)
    D = np.zeros((3, 6), dtype=int)
    D[:, 3] = 1
    starts, cost = _starts(st, D, np.zeros(6, bool), stockout_rupees=50.0)
    assert starts == {(2, 1): 1} and cost == pytest.approx(0.0)


def test_hand_case_stockout_and_rush_lock():
    st = StationState(1, 0, [], [2], [7], return_slots=9)
    D = np.zeros((2, 6), dtype=int)
    D[:, 1] = 1  # a driver before any pack can be full: one stockout in every scenario
    _, cost = _starts(st, D, np.zeros(6, bool), stockout_rupees=50.0)
    assert cost == pytest.approx(50.0)
    # baseline starts the pack now (full at slot 2); a rush at slot 2 locks that in
    assert baseline_finished(st, 6).tolist() == [0, 0, 1, 1, 1, 1]
    D = np.zeros((2, 6), dtype=int)
    D[:, 5] = 1
    rush = np.zeros(6, bool)
    rush[2] = True
    starts, _ = _starts(st, D, rush, stockout_rupees=50.0, rush_lock=True)
    assert starts == {(2, 0): 1}
    starts, _ = _starts(st, D, rush, stockout_rupees=50.0, rush_lock=False)
    assert starts == {(2, 3): 1}  # without the lock: just in time for slot 5


def test_cvar_plans_for_the_bad_scenarios():
    # one scenario in four wants a pack at slot 2 (hold 1/slot, stockout 10). Start now:
    # scenario costs [0, 4, 4, 4] (held full slots 2-5 when nobody comes); wait: [10, 0, 0, 0].
    # Mean: 3 vs 2.5 -> wait. Worst 25 %: 4 vs 10 -> start now.
    st = StationState(1, 0, [], [2], [7], return_slots=9)
    D = np.zeros((4, 6), dtype=int)
    D[0, 2] = 1
    mean, _ = _starts(st, D, np.zeros(6, bool), stockout_rupees=10.0)
    worst, _ = _starts(st, D, np.zeros(6, bool), stockout_rupees=10.0, risk_alpha=0.75)
    assert mean == {} and worst == {(2, 0): 1}


def test_demand_slots_keep_hourly_counts():
    paths = np.array([[5, 4, 0]])
    d = demand_slots(paths, 30.0, 6, 15.0)
    # hour 0: 5 over 4 slots -> 2,1,1,1; start 30 min in -> its last two slots (1, 1); then
    # hour 1: 4 -> 1,1,1,1
    assert d.tolist() == [[1, 1, 1, 1, 1, 1]]
    assert demand_slots(paths, 0.0, 12, 15.0).sum() == 9


def test_param_space_defaults_load():
    k = default_knobs()
    assert 48 <= k.horizon_slots <= 96 and k.n_scenarios > 0 and k.rush_lock
