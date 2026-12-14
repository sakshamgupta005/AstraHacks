from __future__ import annotations

import numpy as np

from bg.forecast.model import DriverIntent, ForecastParams, apply_intents
from bg.loyalty.rules import CoinLedger, LoyaltyParams, intent_outcome, reliability


def test_ledger_is_idempotent_and_capped():
    led = CoinLedger(daily_cap=10)
    assert led.earn("k1", "D1", 0, 1, 6, "intent", "") == 6
    assert led.earn("k1", "D1", 0, 1, 6, "intent", "") == 0  # same key: no double credit
    assert led.earn("k2", "D1", 0, 1, 6, "intent", "") == 4  # cap
    assert led.earn("k3", "D1", 0, 2, 6, "intent", "") == 6  # next day
    assert led.balance("D1") == 16
    assert led.spend("r1", "D1", 0, 2, 16, "offer") and led.balance("D1") == 0
    assert not led.spend("r2", "D1", 0, 2, 1, "offer")


def test_intent_rules(params):
    lp = LoyaltyParams.from_params(params)
    t = 1_000_000.0
    kept, coins, _ = intent_outcome(3, t, t - 3600, 3, t + 15 * 60, lp)
    assert kept and coins == lp.intent_coins
    assert intent_outcome(3, t, t - 3600, 3, t + 25 * 60, lp)[:2] == (False, 0)  # late
    assert intent_outcome(3, t, t - 3600, 4, t, lp)[:2] == (False, 0)  # other station
    assert intent_outcome(3, t, t - 5 * 60, 3, t, lp)[:2] == (True, 0)  # < 10 min ahead


def test_reliability_weights_intents(params):
    assert reliability(0, 0, (1, 1)) == 0.5
    assert reliability(9, 10, (1, 1)) > reliability(2, 10, (1, 1))
    fp = ForecastParams.from_params(params)
    live = np.zeros(2)
    _, add = apply_intents(live, np.zeros(1), np.array([0]), [DriverIntent(1, 0.5, 0, 0.3)], 1, fp)
    assert add[1] == 0.3
