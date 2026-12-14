"""Loyalty rules shared by the simulator and the API: earning, the coin ledger, driver
reliability and the partner-offer catalogue. All numbers come from `params.yaml: loyalty.*`
(every one an assumption).

Coins are a loyalty loop that buys better forecast data (intents) and a little off-peak
shifting. They are not a battery-savings lever: drivers cause ~0.4 % of wear.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bg.common.config import Params


@dataclass(frozen=True)
class LoyaltyParams:
    intent_coins: int
    window_s: float
    min_lead_s: float
    max_lead_s: float
    honour_rate: float
    prior: tuple[float, float]
    offpeak_coins: int
    offpeak_quantile: float
    shift_max_h: float
    offpeak_min_soc: float
    gentle_coins: int
    gentle_quantile: float
    daily_cap: int
    redeem_prob: float
    offers: list[dict[str, Any]]

    @classmethod
    def from_params(cls, p: Params) -> LoyaltyParams:
        f = "loyalty."
        a, b = p(f + "reliability_prior")
        return cls(
            intent_coins=int(p(f + "intent_coins")),
            window_s=float(p(f + "intent_window_min")) * 60.0,
            min_lead_s=float(p(f + "intent_min_lead_min")) * 60.0,
            max_lead_s=float(p(f + "intent_max_lead_min")) * 60.0,
            honour_rate=float(p(f + "intent_honour_rate")),
            prior=(float(a), float(b)),
            offpeak_coins=int(p(f + "offpeak_coins")),
            offpeak_quantile=float(p(f + "offpeak_quantile")),
            shift_max_h=float(p(f + "offpeak_shift_max_h")),
            offpeak_min_soc=float(p(f + "offpeak_min_soc_pct")),
            gentle_coins=int(p(f + "gentle_coins")),
            gentle_quantile=float(p(f + "gentle_quantile")),
            daily_cap=int(p(f + "daily_cap_coins")),
            redeem_prob=float(p(f + "redeem_prob_per_swap")),
            offers=list(p(f + "offers")),
        )


def reliability(kept: float, made: float, prior: tuple[float, float]) -> float:
    """Posterior mean share of intents kept: the weight a driver's intent gets."""
    a, b = prior
    return (kept + a) / (made + a + b)


def intent_outcome(
    declared_station: Any,
    expected_ts: float,
    created_ts: float,
    swap_station: Any,
    swap_ts: float,
    lp: LoyaltyParams,
) -> tuple[bool, int, str]:
    """(kept, coins, reason) for an intent settled by a swap."""
    kept = swap_station == declared_station and abs(swap_ts - expected_ts) <= lp.window_s
    if not kept:
        where = "other station" if swap_station != declared_station else "outside the window"
        return False, 0, f"intent missed ({where})"
    if expected_ts - created_ts < lp.min_lead_s:
        return True, 0, "intent kept, but made < 10 min ahead: no coins"
    return True, lp.intent_coins, "intent kept"


@dataclass
class Txn:
    key: str  # idempotency key
    driver: Any
    ts: float
    day: int
    coins: int  # + earn, - spend
    kind: str  # intent | offpeak | gentle | partial_pack | redeem
    reason: str


@dataclass
class CoinLedger:
    """Append-only, idempotent coin ledger with a daily earning cap per driver."""

    daily_cap: int
    txns: list[Txn] = field(default_factory=list)
    _keys: set[str] = field(default_factory=set)
    _earned: dict[tuple[Any, int], int] = field(default_factory=dict)
    _balance: dict[Any, int] = field(default_factory=dict)

    def earn(self, key: str, driver, ts: float, day: int, coins: int, kind: str, reason: str):
        """Credit up to the day's remaining cap. Returns the coins credited (0 if a
        duplicate key or the cap is reached)."""
        if key in self._keys or coins <= 0:
            return 0
        left = self.daily_cap - self._earned.get((driver, day), 0)
        got = max(min(coins, left), 0)
        if got == 0:
            return 0
        self._append(Txn(key, driver, ts, day, got, kind, reason))
        self._earned[(driver, day)] = self._earned.get((driver, day), 0) + got
        return got

    def spend(self, key: str, driver, ts: float, day: int, coins: int, reason: str) -> bool:
        if key in self._keys or self.balance(driver) < coins:
            return False
        self._append(Txn(key, driver, ts, day, -coins, "redeem", reason))
        return True

    def _append(self, t: Txn) -> None:
        self.txns.append(t)
        self._keys.add(t.key)
        self._balance[t.driver] = self._balance.get(t.driver, 0) + t.coins

    def balance(self, driver) -> int:
        return self._balance.get(driver, 0)

    def issued(self) -> int:
        return sum(t.coins for t in self.txns if t.coins > 0)

    def issued_by_kind(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for t in self.txns:
            if t.coins > 0:
                out[t.kind] = out.get(t.kind, 0) + t.coins
        return out


def affordable_offer(offers: list[dict[str, Any]], balance: int) -> dict[str, Any] | None:
    """The most valuable offer the driver can afford (offers are per station; the same
    catalogue at every partner shop in this model)."""
    ok = [o for o in offers if o["coins"] <= balance]
    return max(ok, key=lambda o: o["coins"]) if ok else None
