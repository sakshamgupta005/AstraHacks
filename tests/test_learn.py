"""Part B: price learning, toolkit order, guardrails, coin economy (Session 7, B2-B4)."""

from __future__ import annotations

import numpy as np
import pytest

from bg.common.config import load_params
from bg.learn.belief import PriceBelief
from bg.learn.coins import CoinBook, CoinRates, fleet_owner_points, shop_points
from bg.learn.toolkit import (
    AskContext,
    Guardrails,
    Tool,
    apply_answer,
    base_swap_price,
    choose_tool,
    reserve_ok,
)


@pytest.fixture(scope="module")
def p():
    return load_params()


def _belief(n=1):
    return PriceBelief(n, np.log(18.0), 1.0, 1 / 9, 10.0)


def test_belief_learns_a_driver_price():
    rng = np.random.default_rng(0)
    b = _belief()
    true = 60.0  # coins per minute, ~3x the prior
    for _ in range(80):
        m = 5.0
        c = b.coins_for(b.sample(0, rng), m, 0.7)
        yes = rng.random() < 1 / (1 + np.exp(-(c - true * m) * b.k))
        b.update(0, c, m, yes)
    assert abs(np.log(b.median(0) / true)) < 0.35
    assert b.sd_log(0) < 0.5


def test_belief_stays_put_without_data():
    b = _belief()
    assert b.sd_log(0) == pytest.approx(1.0, abs=0.05)


def test_toolkit_order():
    assert choose_tool(AskContext(full_here=True)) is Tool.NONE
    assert choose_tool(AskContext(full_here=True, evening_ok=True)) is Tool.EVENING_PACK
    short = dict(full_here=False, look_ahead_ok=True, partial_here=True)
    assert choose_tool(AskContext(redirect_ok=True, **short)) is Tool.REDIRECT
    assert choose_tool(AskContext(**short)) is Tool.LOOK_AHEAD
    assert choose_tool(AskContext(full_here=False, partial_here=True)) is Tool.PACK_70


def test_guardrails(p):
    g = Guardrails.from_params(p)
    ok = dict(
        coins=100,
        offers_today=0,
        soc_returned=25.0,
        soc_after_ask=40.0,
        budget_left_rupees=1000.0,
        coin_cost_rupees=0.05,
    )
    assert g.check(**ok) == (True, "ok")
    assert not g.check(**{**ok, "soc_after_ask": 10.0})[0]  # below on-road reserve
    assert not g.check(**{**ok, "offers_today": g.max_per_day})[0]  # daily cap
    assert not g.check(**{**ok, "soc_returned": 75.0})[0]  # anti-farming
    assert not g.check(**{**ok, "budget_left_rupees": 1.0})[0]  # cost <= wear savings
    assert not g.check(**{**ok, "coins": g.max_coins + 1})[0]


def test_offer_is_optional_and_price_is_the_same_for_all(p):
    assert apply_answer([3, 4], [7, 3, 4], accepted=False) == [3, 4]
    assert apply_answer([3, 4], [7, 3, 4], accepted=True) == [7, 3, 4]
    assert len({base_swap_price(True, p) for _ in range(50)}) == 1


def test_reserve_rule():
    assert reserve_ok(30.0, 1.0, 10.0, 15.0)
    assert not reserve_ok(20.0, 1.0, 10.0, 15.0)


def test_coin_economy(p):
    r = CoinRates.from_params(p)
    assert r.driver_rupees_per_coin > 1 / r.cashout_per_rupee  # cash-out slightly worse
    book = CoinBook(r, seed=1)
    book.earn(5, 90, testing=True, week=0)
    book.earn(5, 90, testing=False, week=1)
    assert book.sheets[5].balance == 180
    got = sum(book.redeem_at_swap(5, 70.0) for _ in range(3))
    assert got == 180 and book.sheets[5].balance == 0
    assert book.testing_by_week() == {0: 90}
    assert 0 < book.company_cost_rupees() <= 180 / r.cashout_per_rupee
    assert shop_points(1.0, 24, True, p) > shop_points(0.5, 0, False, p) > 0
    assert fleet_owner_points(10, p) == 10


def test_engine_respects_the_wall():
    """The nudge engine is driven through the guard; reading hidden traits must fail."""
    from datetime import UTC, datetime

    from bg.common.config import load_sim_config
    from bg.learn.nudge import NudgeEngine
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.v2.guard import HiddenTruthError
    from bg.sim.v2.world import WorldV2

    p = load_params()
    w = WorldV2(
        "delhi",
        load_sim_config(),
        p,
        BaselinePolicy(p),
        datetime(2027, 2, 1, tzinfo=UTC),
        300,
        3,
        story=False,
    )
    w.attach_nudger(NudgeEngine(p, "learn"))
    for _ in range(4 * 120):
        w.step(30)
    with pytest.raises(HiddenTruthError):
        w.nudger._view.drivers.rigidity  # noqa: B018


def test_grouped_prior_and_recency():
    """Session 8: a driver with no answers starts from his group's estimate; forgetting
    lowers the weight of old answers."""
    b = PriceBelief(3, np.log(18.0), 1.0, 1 / 9, 10.0)
    for _ in range(40):  # drivers 0 and 1 (same group) say no to generous offers
        for d in (0, 1):
            b.update(d, 600, 5.0, False)
    b.set_group_priors(np.array([1, 1, 2]), 0.6)
    assert b.mean_log(2) == pytest.approx(np.log(18.0), abs=0.05)  # other group unchanged
    fresh = PriceBelief(3, np.log(18.0), 1.0, 1 / 9, 10.0)
    fresh.loglik[:2] = b.loglik[:2]
    fresh.weight[:2] = b.weight[:2]
    fresh.set_group_priors(np.array([1, 1, 1]), 0.6)
    assert fresh.mean_log(2) > np.log(18.0) + 1.0  # driver 2 inherits a high group price
    w0 = b.weight[0]
    b.forget(0.9)
    assert b.weight[0] == pytest.approx(0.9 * w0)


def test_willingness_drift_pulls_back(p):
    """ADR 015: the drift is a slow walk around the driver's own average (AR(1))."""
    from bg.sim.v2.sources import S

    rho, sd = S("willingness.drift_rho"), S("willingness.drift_sd")
    rng = np.random.default_rng(0)
    z = np.full(2000, 1.0)
    for _ in range(60):
        z = rho * z + sd * np.sqrt(1 - rho * rho) * rng.standard_normal(z.size)
    assert abs(z.mean()) < 0.1 and abs(z.std() - sd) < 0.05
