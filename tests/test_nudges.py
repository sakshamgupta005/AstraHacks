"""Nudges only when they genuinely help; unresponsive drivers stop being asked."""

from __future__ import annotations

from bg.loyalty.nudges import Nudges
from bg.sim.policies.scheduler import OvernightScheduler
from bg.sim.world import World
from tests.conftest import START


def _world(sim_cfg, params):
    w = World(sim_cfg, params, OvernightScheduler(params), START, n_batteries=2000, seed=7)
    w.nudges = Nudges(w, params)
    return w


def test_no_alternative_offer_while_usual_station_has_a_full_pack(sim_cfg, params):
    w = _world(sim_cfg, params)
    inv, full = w.inventory, w.full_soc
    has_full = [s for s in range(w.stations.n) if any(w.soc[b] >= full for b in inv.ready[s])]
    s = has_full[0]
    other = int(w.stations.nearest_other[s])
    assert w.nudges.alternative(w, 0, s, other) == (s, other)
    assert w.nudges.stats["alt_offered"] == 0


def test_alternative_offer_when_it_helps(sim_cfg, params):
    w = _world(sim_cfg, params)
    inv, full = w.inventory, w.full_soc
    s = next(
        s
        for s in range(w.stations.n)
        if any(w.soc[b] >= full for b in inv.ready[int(w.stations.nearest_other[s])])
        and w.open_mask()[int(w.stations.nearest_other[s])]
    )
    for b in list(inv.ready[s]):  # usual station: no full pack
        w.soc[b] = 50.0
    w.nudges.willing[:] = 1.0
    other = int(w.stations.nearest_other[s])
    assert w.nudges.alternative(w, 3, s, other) == (other, s)
    assert w.nudges.stats["alt_accepted"] == 1
    assert w.nudges.ledger.balance(3) == w.nudges.np.alt_coins


def test_unresponsive_driver_is_not_asked_again(sim_cfg, params):
    w = _world(sim_cfg, params)
    n = w.nudges
    n.offered[5], n.accepted[5] = 20, 0
    assert not n._may_ask(w, 5, 3)
    assert n.stats["skipped_unresponsive"] == 1
