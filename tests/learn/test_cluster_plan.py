from dataclasses import replace
from itertools import product

import pytest

from bg.brain.mpc.model import StationState
from bg.learn.cluster_plan import ClusterStation, RedirectCandidate, plan_cluster


def station(id_, demand, *, ready=0, wait=(), finishing=(), floor=None):
    stock = StationState(
        chargers=1,
        full_now=ready,
        finishing=list(finishing),
        waiting_slots=[duration for _, duration in wait],
        waiting_ids=[pack for pack, _ in wait],
        return_slots=1,
    )
    return ClusterStation(id_, stock, demand, floor or (0,) * len(demand), 0.1)


def test_joint_plan_moves_a_charge_start_to_the_offered_shop():
    stations = [
        station(10, (0, 2, 0), wait=[(100, 1)]),
        station(20, (0, 0, 0), ready=1, wait=[(200, 1)]),
        station(30, (0, 0, 0)),
    ]
    offer = RedirectCandidate(7, 10, 20, 1, 2, 1.0, 0.0, offer_slot=1)

    without = plan_cluster(stations, [], stockout_rupees=60)
    with_redirect = plan_cluster(stations, [offer], stockout_rupees=60)

    assert without.charge_now[10] == (100,)
    assert without.charge_now[20] == ()
    assert without.expected_unserved_packs == 1
    assert with_redirect.charge_now[10] == ()
    assert with_redirect.charge_now[20] == (200,)
    assert with_redirect.redirects_now == ()
    assert with_redirect.scheduled_redirects == (offer,)
    assert with_redirect.expected_unserved_packs == 0


def test_origin_keeps_its_decline_case_service_floor():
    stations = [
        station(10, (0, 2), wait=[(100, 1)], floor=(0, 1)),
        station(20, (0, 0), ready=2),
        station(30, (0, 0)),
    ]
    offer = RedirectCandidate(7, 10, 20, 1, 2, 1.0, 0.0)

    plan = plan_cluster(stations, [offer], stockout_rupees=60)

    assert plan.scheduled_redirects == (offer,)
    assert plan.charge_now[10] == (100,)


def test_expected_demand_never_divides_physical_destination_capacity():
    stations = [station(10, (4,)), station(20, (0,), ready=3), station(30, (0,))]
    offers = [RedirectCandidate(d, 10, 20, 0, 2, 0.4, 0.0) for d in (7, 8)]

    plan = plan_cluster(stations, offers, stockout_rupees=60)

    assert len(plan.redirects_now) == 1
    assert plan.expected_unserved_packs == pytest.approx(3.2)


def test_a_proactive_offer_uses_stock_at_its_own_arrival_slot():
    stations = [
        station(10, (2, 0)),
        station(20, (0, 0), ready=1, finishing=[1]),
        station(30, (0, 0)),
    ]
    offer = RedirectCandidate(7, 10, 20, 0, 2, 1.0, 0.0, target_slot=1)

    plan = plan_cluster(stations, [offer], stockout_rupees=60)

    assert plan.redirects_now == (offer,)
    assert plan.expected_unserved_packs == 0


def test_planner_uses_the_follow_through_probability_and_limits_offers_per_driver():
    stations = [station(10, (2,)), station(20, (0,), ready=2), station(30, (0,), ready=2)]
    cheap = RedirectCandidate(7, 10, 20, 0, 2, 0.2, 0.0)
    likely = RedirectCandidate(7, 10, 30, 0, 2, 0.9, 10.0)

    plan = plan_cluster(stations, [cheap, likely], stockout_rupees=60)

    assert plan.redirects_now == (likely,)
    assert plan.expected_unserved_packs == pytest.approx(0.2)


def test_does_not_offer_stock_the_destination_needs_in_a_later_slot():
    stations = [station(10, (2, 0)), station(20, (0, 2), ready=2), station(30, (0, 0))]
    offer = RedirectCandidate(7, 10, 20, 0, 2, 1.0, 0.0)

    plan = plan_cluster(stations, [offer], stockout_rupees=60)

    assert plan.scheduled_redirects == ()
    assert plan.expected_unserved_packs == 2


def test_existing_charger_occupancy_is_reserved_and_infeasible_floor_falls_back():
    stations = [
        station(10, (0, 2), wait=[(100, 1)], finishing=[1], floor=(0, 2)),
        station(20, (0, 0)),
        station(30, (0, 0)),
    ]

    assert plan_cluster(stations, [], stockout_rupees=60) is None


def test_requires_demand_for_each_distinct_driver_at_the_original_shop():
    stations = [station(10, (2,)), station(20, (0,), ready=2), station(30, (0,), ready=2)]
    offers = [RedirectCandidate(d, 10, 20, 0, 2, 0.9, 0) for d in (7, 8)]

    with pytest.raises(ValueError, match="candidate drivers' source demand"):
        plan_cluster(stations, offers, stockout_rupees=60)


def test_closed_target_is_dropped_even_if_it_has_enough_stock():
    stations = [
        replace(station(10, (2,)), open_slots=(False,)),
        replace(station(20, (0,), ready=2), open_slots=(False,)),
        station(30, (0,), ready=2),
    ]
    closed = RedirectCandidate(7, 10, 20, 0, 2, 1.0, 0.0)
    open_ = RedirectCandidate(7, 10, 30, 0, 2, 0.8, 5.0)

    plan = plan_cluster(stations, [closed, open_], stockout_rupees=60)

    assert plan.redirects_now == (open_,)
    assert plan.expected_unserved_packs == pytest.approx(0.4)


def test_outage_blocks_starts_and_requires_a_fresh_snapshot_if_it_interrupts_a_charge():
    waiting = replace(station(10, (0, 0, 1), wait=[(100, 1)]), charger_capacity=(0, 1, 1))
    others = [station(20, (0, 0, 0)), station(30, (0, 0, 0))]

    delayed = plan_cluster([waiting, *others], [], stockout_rupees=60)

    assert delayed.charge_now[10] == ()
    assert delayed.expected_unserved_packs == 0
    interrupted = replace(waiting, stock=replace(waiting.stock, finishing=[2]))
    assert plan_cluster([interrupted, *others], [], stockout_rupees=60) is None


def test_single_slot_planner_agrees_with_enumeration_on_small_clusters():
    demand = (2, 1, 0)
    offers = (
        (
            None,
            RedirectCandidate(1, 0, 1, 0, 2, 0.8, 7.0),
            RedirectCandidate(1, 0, 2, 0, 2, 0.5, 3.0),
        ),
        (
            None,
            RedirectCandidate(2, 1, 0, 0, 1, 0.6, 3.0),
            RedirectCandidate(2, 1, 2, 0, 1, 0.4, 0.0),
        ),
    )

    def objective(selected, stock):
        inbound = [0, 0, 0]
        expected = list(demand)
        for offer in selected:
            inbound[offer.destination] += offer.packs
            expected[offer.origin] -= offer.packs * offer.follow_through
            expected[offer.destination] += offer.packs * offer.follow_through
        if any(
            packs and local + packs > ready
            for packs, local, ready in zip(inbound, demand, stock, strict=True)
        ):
            return float("inf")
        unmet = sum(max(local - ready, 0.0) for local, ready in zip(expected, stock, strict=True))
        held = sum(max(ready - local, 0.0) for local, ready in zip(expected, stock, strict=True))
        return 60.0 * unmet + 0.1 * held + sum(offer.expected_cost_rupees for offer in selected)

    choices = [tuple(o for o in pair if o is not None) for pair in product(*offers)]
    for stock in product(range(3), repeat=3):
        cluster = [station(i, (demand[i],), ready=stock[i]) for i in range(3)]
        plan = plan_cluster(
            cluster, [o for group in offers for o in group if o], stockout_rupees=60
        )

        assert objective(plan.redirects_now, stock) == pytest.approx(
            min(objective(pair, stock) for pair in choices)
        )
        assert plan.modeled_cost_rupees == pytest.approx(objective(plan.redirects_now, stock))
