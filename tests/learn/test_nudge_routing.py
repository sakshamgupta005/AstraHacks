import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from bg.learn.nudge import NudgeEngine


@pytest.fixture
def routing_case(params):
    # Driver 0 is at station 0. Both alternatives have a full pair and a spare.
    world = SimpleNamespace(
        now=datetime(2027, 2, 1, 12, 30, tzinfo=UTC),
        tz=timedelta(hours=5, minutes=30),
        drivers=SimpleNamespace(n=2, segment=np.array([0, 0]), home=np.array([0, 1])),
        stations=SimpleNamespace(n=3, lat=np.array([28.6, 28.61, 28.63]), lon=np.full(3, 77.2)),
        drv_lat=np.array([28.6, 28.61]),
        drv_lon=np.full(2, 77.2),
        driver_batt=np.array([0, 7]),
        soc=np.array([17.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 25.0, 50.0, 50.0]),
        full_soc=98.0,
        open_h=np.zeros(3),
        close_h=np.full(3, 24.0),
        inventory=SimpleNamespace(ready=[[], [1, 2, 3], [4, 5, 6]], charging=[[], [], []]),
    )

    def local_hour(ts):
        local = ts + world.tz
        return local.hour + local.minute / 60

    world.local_hour = local_hour
    world.open_mask = lambda: (
        (world.open_h <= local_hour(world.now)) & (local_hour(world.now) < world.close_h)
    )
    engine = NudgeEngine(params, mode="naive")
    engine._setup(world)
    return engine, world


def redirect(engine, world):
    return engine.propose(world, 0, "redirect", {"order": [0], "k": 2, "soc_in": world.soc[0]})


def test_redirect_ranks_reachable_shops(routing_case):
    engine, world = routing_case
    engine.bad_seen[0, 1] = 20  # enough to favor station 2 when both shops are reachable
    world.soc[0] = 30.0
    assert redirect(engine, world)["target"] == 2

    world.soc[0] = 17.0
    assert redirect(engine, world)["target"] == 1


def test_no_offer_if_no_stocked_shop_is_reachable(routing_case):
    engine, world = routing_case
    world.soc[0] = engine.guard.reserve_pct

    assert redirect(engine, world) is None
    assert engine.skips["redirect: reserve"] == 1
    assert engine.offers_today[0] == 0


@pytest.fixture
def lookahead_case(routing_case):
    engine, world = routing_case
    engine.bad_seen[0, 1] = 20
    engine.planner = SimpleNamespace(
        _active=True,
        fc=SimpleNamespace(
            hourly=lambda *_: np.array([[3.0] * 4, [0.0] * 4, [0.0] * 4]),
            arrivals=lambda _: (None, np.array([1.0, np.nan]), np.ones(2)),
            station=np.array([0, 1]),
            swap_soc=np.array([17.0, 25.0]),
            fleet_swap_soc=17.0,
        ),
        cfg=SimpleNamespace(phi=1.0, phi0=0.0, hours_to_full=lambda _: 1.0),
    )
    offers = []

    def ask(driver, station, offer):
        offers.append((station, offer["eta_h"]))
        engine.result(world, driver, offer, accepted=True)
        return True

    world._lookahead_ask = ask
    return engine, world, offers


def test_lookahead_keeps_a_reachable_forecast_alternative(lookahead_case):
    engine, world, offers = lookahead_case

    engine._lookahead(world, world.soc[world.driver_batt])

    assert offers == [(1, 1.0)]
    assert engine.log[-1]["eta_h"] == 1.0
    assert engine.log[-1]["distance_km"] == pytest.approx(1.443)
    assert engine.log[-1]["follow_through"]["status"] == "pending"

    world.now += timedelta(hours=1)
    engine.on_swap(world, 1, world.now, driver=0)
    engine.on_swap(world, 1, world.now, driver=0)  # second pack of the same visit

    assert json.loads(json.dumps(engine.log))[-1]["follow_through"]["status"] == "swap_at_target"
    assert engine.summary()["lookahead_follow_through"]["swap_at_target"] == 1


def test_lookahead_does_not_send_a_competing_offer_for_a_booked_driver(lookahead_case):
    engine, world, offers = lookahead_case
    engine.slot_confirmed(world, 0, 2, world.now.timestamp() + 3600, 0)

    engine._lookahead(world, world.soc[world.driver_batt])

    assert offers == []
    assert engine.offers_today[0] == 0


def test_lookahead_uses_the_forecast_spare_after_bookings(lookahead_case):
    engine, world, offers = lookahead_case
    world.soc[0] = 30.0
    engine.bad_seen[0, 1] = 0
    engine.slot_confirmed(world, 1, 1, world.now.timestamp() + 90 * 60, 0)

    engine._lookahead(world, world.soc[world.driver_batt])

    assert offers == [(2, 1.0)]


def test_booking_accounts_for_promises_from_an_earlier_hour(lookahead_case):
    engine, world, _ = lookahead_case
    engine.naive_coins = 1
    engine.planner.fc.arrivals = lambda _: (None, np.array([1.0, 2.0]), np.ones(2))
    engine.planner.fc.station[:] = 0
    engine._margin50 = np.array([[0.0] * 4, [3.0] * 4, [0.0] * 4])
    held = []

    def book(driver, station, time, offer):
        held.append((driver, station))
        return True

    world._book_ask = book
    engine._bookings(world, world.soc[world.driver_batt])

    assert held == [(0, 1)]
    assert engine._firm_now(world.now.timestamp(), (3, 4))[1].tolist() == [0.0, 1.6, 0.0, 0.0]


def test_booking_checks_stock_from_the_hold_start(lookahead_case):
    engine, world, _ = lookahead_case
    engine.naive_coins = 1
    engine._margin50 = np.array([[0.0] * 4, [1.0, 3.0, 3.0, 3.0], [0.0] * 4])
    offered = []
    world._book_ask = lambda driver, station, time, offer: offered.append((driver, station))

    engine._bookings(world, world.soc[world.driver_batt])

    assert offered == []


def test_lookahead_expiry_records_no_observed_swap(routing_case):
    engine, world = routing_case
    offer = {
        "kind": "lookahead",
        "target": 1,
        "eta_h": 1.0,
        "coins": 150,
        "minutes_est": 5.0,
        "testing": False,
        "value_rupees": 40.0,
    }
    engine.result(world, 0, offer, accepted=True)

    world.now += timedelta(hours=3, minutes=1)
    engine.hourly(world)

    assert engine.log[-1]["accepted"] is True
    assert engine.log[-1]["follow_through"]["status"] == "no_swap_observed"


@pytest.mark.parametrize("first_accepts", [True, False])
def test_lookahead_accounts_for_earlier_accepted_offers(lookahead_case, first_accepts):
    engine, world, _ = lookahead_case
    world.close_h[2] = 0.0
    engine.planner.fc.arrivals = lambda _: (None, np.array([1.0, 2.0]), np.ones(2))
    engine.planner.fc.station[:] = 0
    asked = []

    def ask(driver, station, offer):
        asked.append((driver, station))
        accepted = driver == 1 or first_accepts
        engine.result(world, driver, offer, accepted=accepted)
        return accepted

    world._lookahead_ask = ask

    engine._lookahead(world, world.soc[world.driver_batt])

    assert asked == ([(0, 1)] if first_accepts else [(0, 1), (1, 1)])
    if first_accepts:
        world.now += timedelta(hours=1)
        engine._lookahead(world, world.soc[world.driver_batt])
        assert asked == [(0, 1)]

        # The first visit has completed, and the shop reports enough stock for another offer.
        engine.on_swap(world, 1, world.now, driver=0)
        engine._lookahead(world, world.soc[world.driver_batt])
        assert asked == [(0, 1), (1, 1)]


@pytest.mark.parametrize("speed_factor, expected_target", [(None, 1), (0.5, 2)])
def test_redirect_checks_posted_hours_at_estimated_arrival(
    routing_case, speed_factor, expected_target
):
    engine, world = routing_case
    world.soc[0] = 30.0
    world.close_h[1] = 18 + 8 / 60  # first shop is about six minutes away at normal speed
    if speed_factor is not None:
        engine.public_traffic = SimpleNamespace(factor_utc=lambda now, tz: speed_factor)

    offer = redirect(engine, world)

    assert offer["target"] == expected_target
    road_km = 111.0 * (world.stations.lat[expected_target] - world.drv_lat[0]) * engine.circ
    expected_minutes = road_km * 60 / (engine.kmh[0] * (speed_factor or 1.0)) + 2.0
    assert offer["minutes_est"] == pytest.approx(expected_minutes)


def test_redirect_skips_if_all_reachable_shops_close_before_arrival(routing_case):
    engine, world = routing_case
    world.close_h[1] = 18 + 1 / 60

    assert redirect(engine, world) is None
    assert engine.skips["redirect: closed at estimated arrival"] == 1
    assert engine.offers_today[0] == 0


def test_redirect_can_arrive_after_midnight_at_a_24_hour_shop(routing_case):
    engine, world = routing_case
    world.now = world.now.replace(hour=18, minute=28)  # 23:58 IST

    assert redirect(engine, world)["target"] == 1


def test_redirect_uses_stock_left_after_other_drivers_holds(routing_case):
    engine, world = routing_case
    world.soc[0] = 30.0
    engine.slot_confirmed(world, 1, 1, world.now.timestamp(), 0)

    assert redirect(engine, world)["target"] == 2

    world.inventory.ready[1].extend([8, 9])
    world.soc[[8, 9]] = 100.0
    assert redirect(engine, world)["target"] == 1


def test_held_stock_at_original_shop_can_trigger_redirect(routing_case):
    engine, world = routing_case
    world.inventory.ready[0] = [4, 5]
    world.inventory.ready[2] = [6]
    engine.slot_confirmed(world, 1, 0, world.now.timestamp(), 0)

    assert redirect(engine, world)["target"] == 1


def test_redirect_counts_own_held_packs_as_available(routing_case):
    engine, world = routing_case
    world.inventory.ready[0] = [4, 5]
    world.inventory.ready[2] = [6]
    engine.slot_confirmed(world, 0, 0, world.now.timestamp(), 0)

    assert redirect(engine, world) is None
    assert engine.skips["redirect: full packs here"] == 1


def test_redirect_counts_packs_during_the_hold_until_outcome(routing_case):
    engine, world = routing_case
    engine.slot_confirmed(world, 1, 1, world.now.timestamp() + 46 * 60, 0)

    assert redirect(engine, world)["target"] == 1

    world.now += timedelta(minutes=1)
    assert redirect(engine, world) is None

    engine.booking_outcome(world, 1, False, 1)
    assert redirect(engine, world)["target"] == 1


@pytest.mark.parametrize("has_replacement", [True, False])
def test_redirect_respects_booking_handoff_or_extended_hold(routing_case, has_replacement):
    engine, world = routing_case
    now = world.now.timestamp()
    engine.slot_confirmed(world, 1, 1, now, 0)
    engine.running_late(world, 1, now + 2 * 3600)
    engine.planner = SimpleNamespace(cfg=SimpleNamespace(hours_to_full=lambda _: 0.25))
    world.inventory.waiting = [[], [8, 9], []]
    world.inventory.free_chargers = [[], [0, 1] if has_replacement else [], []]
    handoffs = []
    extensions = []

    def handoff(driver, p10, p50, packs):
        handoffs.append((driver, p10, p50, packs))
        return True

    world._handoff = handoff
    world._hold_longer = lambda driver, eta: extensions.append((driver, eta))
    engine.late_check(world)

    if has_replacement:
        assert handoffs[0][3] == [8, 9]
        assert extensions == []
        assert redirect(engine, world)["target"] == 1
        hold_from = datetime.fromtimestamp(handoffs[0][1] - 10 * 60, UTC)
        world.now = hold_from + timedelta(seconds=1)
        assert redirect(engine, world) is None
    else:
        assert handoffs == []
        assert extensions == [(1, now + 2 * 3600)]
        assert redirect(engine, world) is None


def test_redirect_tracks_a_booking_moved_to_another_shop(routing_case):
    engine, world = routing_case
    world.soc[0] = 30.0
    world.inventory.ready[1] = [1]
    eta = world.now.timestamp() + 30 * 60
    engine.slot_confirmed(world, 1, 1, eta, 0)
    engine.planner = SimpleNamespace(cfg=SimpleNamespace(hours_to_full=lambda _: 0.25))
    moves = []
    world._move_booking = lambda driver, shop, time: moves.append((driver, shop, time))

    engine.late_check(world)

    assert moves == [(1, 2, eta)]
    assert redirect(engine, world) is None

    world.inventory.ready[1] = [1, 2, 3]
    assert redirect(engine, world)["target"] == 1


def test_redirect_respects_overnight_hours_at_arrival(routing_case):
    engine, world = routing_case
    world.open_h[1] = 17.0
    world.close_h[1] = 2.0
    world.open_mask = lambda: np.ones(3, dtype=bool)
    assert redirect(engine, world)["target"] == 1


def test_visit_reset_after_snapshot_keeps_standing_slot(routing_case):
    import pickle

    engine, world = routing_case
    engine.slots[0] = (1, 18.0, 0)
    engine.offers_today[0] = 2
    engine.la_today[0] = engine.bk_today[0] = engine.bt_today[0] = True
    restored = pickle.loads(pickle.dumps(engine))
    restored.visit_done(world, 0)
    assert restored.offers_today[0] == 0
    assert not (restored.la_today[0] or restored.bk_today[0] or restored.bt_today[0])
    assert restored.slots[0] == (1, 18.0, 0)
    assert restored.day_sw[42] == [0, 0]
