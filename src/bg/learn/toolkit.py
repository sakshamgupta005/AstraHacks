"""Nudge toolkit and guardrails (B3).

Tools in order of use. Service tools (when the driver's station is short):
  1 full pack(s) here: no offer; 2 redirect now; 3 look-ahead; 7 70 % pack (last resort,
  priced by charge held, no bonus coins).
No-cost tools: 4 best-time suggestion (a message); 5 streaks and tiers (status, no cash).
Wear tool: 6 evening pack, offered at the day's last swap even when full packs exist
(it is the only tool that pays to change a swap that would otherwise go fine).

Guardrails, enforced in `Guardrails.check` (tests/test_learn.py):
  - every offer is optional: a no leaves the driver's own plan untouched;
  - never push a driver below a safe on-road reserve (15 % after the ask);
  - at most `max_per_day` offers per driver per day;
  - total coin cost <= measured wear savings (a running budget);
  - the base swap price is the same for every driver (`base_swap_price`);
  - no coins when the pack being returned is above ~60 % (anti-farming).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from bg.common.config import Params


class Tool(Enum):
    NONE = "none (full pack here)"
    REDIRECT = "redirect now"
    LOOK_AHEAD = "look-ahead"
    BEST_TIME = "best-time suggestion"
    STREAK = "streaks and tiers"
    EVENING_PACK = "evening pack"
    PACK_70 = "70 % pack"


@dataclass
class AskContext:
    full_here: bool
    redirect_ok: bool = False  # a nearby station has ready packs, reachable with reserve
    look_ahead_ok: bool = False  # packs here will be ready by the time he passes
    quiet_hour_known: bool = False
    streak_due: bool = False
    evening_ok: bool = False  # his last swap of the day, light pack covers the ride home
    partial_here: bool = False  # a >= 70 % pack exists here


def choose_tool(ctx: AskContext) -> Tool:
    """First tool that applies, in the documented order."""
    if ctx.full_here:
        if ctx.evening_ok:
            return Tool.EVENING_PACK
        if ctx.streak_due:
            return Tool.STREAK
        if ctx.quiet_hour_known:
            return Tool.BEST_TIME
        return Tool.NONE
    if ctx.redirect_ok:
        return Tool.REDIRECT
    if ctx.look_ahead_ok:
        return Tool.LOOK_AHEAD
    if ctx.partial_here:
        return Tool.PACK_70
    return Tool.NONE


def base_swap_price(first_of_day: bool, p: Params) -> float:
    """Base price: the same for every driver; offers never change it (coins only)."""
    return float(p("coins.first_swap_rupees") if first_of_day else p("coins.later_swap_rupees"))


def reserve_ok(soc_now: float, pct_per_km: float, km: float, reserve: float) -> bool:
    """Enough charge to get there plus the on-road reserve."""
    return soc_now - pct_per_km * km >= reserve


@dataclass
class Guardrails:
    max_per_day: int
    reserve_pct: float
    anti_farm_soc: float
    max_coins: int

    @classmethod
    def from_params(cls, p: Params) -> Guardrails:
        return cls(
            int(p("nudge.max_offers_per_driver_day")),
            float(p("nudge.reserve_pct")),
            float(p("nudge.anti_farm_soc_pct")),
            int(p("nudge.max_coins_per_offer")),
        )

    def check(
        self,
        coins: int,
        offers_today: int,
        soc_returned: float,
        soc_after_ask: float,
        budget_left_rupees: float,
        coin_cost_rupees: float,
    ) -> tuple[bool, str]:
        if coins <= 0:
            return False, "no coins needed"
        if coins > self.max_coins:
            return False, "above the per-offer cap"
        if offers_today >= self.max_per_day:
            return False, "daily offer limit"
        if soc_returned > self.anti_farm_soc:
            return False, "returned pack above the anti-farming level"
        if soc_after_ask < self.reserve_pct:
            return False, "would go below the on-road reserve"
        if coins * coin_cost_rupees > budget_left_rupees:
            return False, "coin budget (wear savings) used up"
        return True, "ok"


def apply_answer(default_plan: list[int], offered_plan: list[int], accepted: bool) -> list[int]:
    """Every offer is optional: a no (or no answer) keeps the driver's own plan."""
    return list(offered_plan) if accepted else list(default_plan)
