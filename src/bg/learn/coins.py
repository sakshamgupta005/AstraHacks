"""Coin economy and spend sheets (B4).

Coins redeem mainly against swaps: `swap_redeem_coins_per_rupee` coins = INR 1 off a swap
(the company's cost is the swap's marginal cost share of that discount). Optional cash-out
at `cashout_coins_per_rupee` (default 10 coins = INR 1), set slightly worse than swap
redemption. Every coin issued is tagged "testing" (the driver's price belief was still
uncertain) or "regular".

Per-driver spend sheet: testing spend, regular spend, coins redeemed (swaps / cash-out),
value returned (Guardian's own estimates: wear avoided in INR, stranding avoided, minutes
saved). The simulator harness scores the same offers against the truth separately (B5).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from bg.common.config import Params


@dataclass(frozen=True)
class CoinRates:
    redeem_per_rupee: float  # coins per INR 1 off a swap
    cashout_per_rupee: float  # coins per INR 1 cash
    marginal_cost_share: float  # company cost of INR 1 swap discount
    cashout_share: float  # share of redemptions taken as cash (assumption)

    @classmethod
    def from_params(cls, p: Params) -> CoinRates:
        return cls(
            float(p("coins.swap_redeem_coins_per_rupee")),
            float(p("coins.cashout_coins_per_rupee")),
            float(p("coins.swap_marginal_cost_rupees")) / float(p("coins.later_swap_rupees")),
            float(p("coins.cashout_share")),
        )

    @property
    def driver_rupees_per_coin(self) -> float:
        """What a coin is worth to the driver (swap redemption, the better route)."""
        return 1.0 / self.redeem_per_rupee

    @property
    def company_rupees_per_coin(self) -> float:
        """Expected company cost of one coin issued (mix of swap redemption and cash)."""
        swap = self.marginal_cost_share / self.redeem_per_rupee
        cash = 1.0 / self.cashout_per_rupee
        return (1 - self.cashout_share) * swap + self.cashout_share * cash


@dataclass
class Sheet:
    testing_coins: int = 0
    regular_coins: int = 0
    redeemed_swap_coins: int = 0
    redeemed_cash_coins: int = 0
    offers: int = 0
    accepted: int = 0
    wear_avoided_rupees: float = 0.0
    stranding_avoided: float = 0.0
    minutes_saved: float = 0.0
    testing_by_week: dict[int, int] = field(default_factory=lambda: defaultdict(int))

    @property
    def balance(self) -> int:
        return (
            self.testing_coins
            + self.regular_coins
            - self.redeemed_swap_coins
            - self.redeemed_cash_coins
        )


class CoinBook:
    def __init__(self, rates: CoinRates, seed: int = 0) -> None:
        self.r = rates
        self.sheets: dict[int, Sheet] = defaultdict(Sheet)
        self.rng = np.random.default_rng(seed)

    def offered(self, drv: int) -> None:
        self.sheets[drv].offers += 1

    def earn(self, drv: int, coins: int, testing: bool, week: int, value: dict | None = None):
        sh = self.sheets[drv]
        sh.accepted += 1
        if testing:
            sh.testing_coins += coins
            sh.testing_by_week[week] += coins
        else:
            sh.regular_coins += coins
        for k, v in (value or {}).items():
            setattr(sh, k, getattr(sh, k) + v)

    def redeem_at_swap(self, drv: int, swap_rupees: float) -> int:
        """At a swap the balance pays up to the swap price (or is cashed out, by share)."""
        sh = self.sheets.get(drv)
        if sh is None or sh.balance <= 0:
            return 0
        if self.rng.random() < self.r.cashout_share:
            c = sh.balance
            sh.redeemed_cash_coins += c
            return c
        c = int(min(sh.balance, swap_rupees * self.r.redeem_per_rupee))
        sh.redeemed_swap_coins += c
        return c

    def company_cost_rupees(self) -> float:
        swap = sum(s.redeemed_swap_coins for s in self.sheets.values())
        cash = sum(s.redeemed_cash_coins for s in self.sheets.values())
        out = sum(s.balance for s in self.sheets.values())
        return (
            swap * self.r.marginal_cost_share / self.r.redeem_per_rupee
            + cash / self.r.cashout_per_rupee
            + out * self.r.company_rupees_per_coin  # liability still outstanding
        )

    def testing_by_week(self) -> dict[int, int]:
        out: dict[int, int] = defaultdict(int)
        for s in self.sheets.values():
            for w, c in s.testing_by_week.items():
                out[w] += c
        return dict(sorted(out.items()))

    def rows(self) -> list[dict]:
        return [
            {
                "driver": d,
                "offers": s.offers,
                "accepted": s.accepted,
                "testing_coins": s.testing_coins,
                "regular_coins": s.regular_coins,
                "redeemed_swap_coins": s.redeemed_swap_coins,
                "redeemed_cash_coins": s.redeemed_cash_coins,
                "balance": s.balance,
                "wear_avoided_rupees": round(s.wear_avoided_rupees, 2),
                "stranding_avoided": round(s.stranding_avoided, 2),
                "minutes_saved": round(s.minutes_saved, 1),
                **{f"testing_w{w}": c for w, c in sorted(s.testing_by_week.items())},
            }
            for d, s in sorted(self.sheets.items())
        ]


def shop_points(followed_plan_share: float, closure_notice_h: float, shelf_cool: bool, p: Params):
    """Shop points for following the charging plan, announcing closures early and keeping
    the shelf cool (per shop-day)."""
    pts = p("coins.shop_points_plan") * max(0.0, min(1.0, followed_plan_share))
    if closure_notice_h >= p("coins.shop_notice_min_h"):
        pts += p("coins.shop_points_notice")
    if shelf_cool:
        pts += p("coins.shop_points_cool")
    return int(round(pts))


def fleet_owner_points(smooth_swaps: int, p: Params) -> int:
    """Fleet-owner points: a few per smooth swap by the owner's drivers."""
    return int(smooth_swaps * p("coins.fleet_points_per_smooth_swap"))
