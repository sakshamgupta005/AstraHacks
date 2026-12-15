"""Personalised nudges: optional offers made only when they genuinely help (Day 4 review).

Three offer types, each always optional, with the rules shown to the driver
(`GET /v1/driver/{id}/nudges/rules`) and a per-driver daily coin cap:
- **alternative station** (+`alt_coins`): your usual station has no full pack right now,
  the nearest one does. Never offered when the usual station has a full pack.
- **swap before the rush** (+`rush_coins`): your pack is within `rush_soc_margin` points of
  your usual swap level, the next hour at your station is a rush hour (top
  `rush_quantile` of its open-hour demand) and it has `rush_min_ready` full packs now.
- **70 % pack now vs wait N min**: the existing partial-pack offer (bg.scheduler.offer),
  only when no full pack is ready; the shop screen shows the same offer.

Responsiveness learning: each driver's acceptance rate is estimated with a Beta prior
(`prior`); a driver whose estimate falls below `min_accept_est` after `min_offers` offers is
not asked again that week (no spam). Drivers' true willingness is hidden in the simulator:
drawn once per driver from Beta(`true_a`, `true_b`), on its own random stream.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from bg.common.config import Params
from bg.forecast.model import habit_rate
from bg.loyalty.rules import CoinLedger

if TYPE_CHECKING:
    from bg.sim.world import World


@dataclass(frozen=True)
class NudgeParams:
    alt_coins: int
    rush_coins: int
    rush_soc_margin: float
    rush_quantile: float
    rush_min_ready: int
    daily_cap: int
    prior: tuple[float, float]
    min_accept_est: float
    min_offers: int
    true_a: float
    true_b: float

    @classmethod
    def from_params(cls, p: Params) -> NudgeParams:
        f = "nudges."
        a, b = p(f + "prior")
        return cls(
            alt_coins=int(p(f + "alt_coins")),
            rush_coins=int(p(f + "rush_coins")),
            rush_soc_margin=float(p(f + "rush_soc_margin_pct")),
            rush_quantile=float(p(f + "rush_quantile")),
            rush_min_ready=int(p(f + "rush_min_ready")),
            daily_cap=int(p(f + "daily_cap_coins")),
            prior=(float(a), float(b)),
            min_accept_est=float(p(f + "min_accept_est")),
            min_offers=int(p(f + "min_offers")),
            true_a=float(p(f + "true_accept_a")),
            true_b=float(p(f + "true_accept_b")),
        )


class Nudges:
    def __init__(self, world: World, params: Params):
        self.np = NudgeParams.from_params(params)
        n = world.drivers.n
        self.willing = np.random.default_rng((world.seed, 9201)).beta(
            self.np.true_a, self.np.true_b, n
        )
        self._rng = np.random.default_rng((world.seed, 9202))
        self.offered = np.zeros(n)
        self.accepted = np.zeros(n)
        self.ledger = (
            world.loyalty.ledger if world.loyalty is not None else CoinLedger(self.np.daily_cap)
        )
        self.stats = {
            k: 0
            for k in (
                "alt_offered",
                "alt_accepted",
                "rush_offered",
                "rush_accepted",
                "skipped_unresponsive",
                "skipped_cap",
            )
        }
        self._rush: np.ndarray | None = None
        self._rush_day: int | None = None
        self._earned_today: dict[tuple[int, int], int] = {}
        self._asked_rush = np.full(n, -1)  # day*24+hour of the last rush ask (once per rush)

    # ----------------------------------------------------------------- helpers

    def estimate(self, drv: int) -> float:
        a, b = self.np.prior
        return (self.accepted[drv] + a) / (self.offered[drv] + a + b)

    def _day(self, world: World) -> int:
        return int((world.now + world.tz).timestamp() // 86400)

    def _may_ask(self, world: World, drv: int, coins: int) -> bool:
        if self.offered[drv] >= self.np.min_offers and self.estimate(drv) < self.np.min_accept_est:
            self.stats["skipped_unresponsive"] += 1
            return False
        if self._earned_today.get((drv, self._day(world)), 0) + coins > self.np.daily_cap:
            self.stats["skipped_cap"] += 1
            return False
        return True

    def _ask(self, world: World, drv: int, kind: str, coins: int, why: str) -> bool:
        self.offered[drv] += 1
        self.stats[f"{kind}_offered"] += 1
        if self._rng.random() >= self.willing[drv]:
            return False
        self.accepted[drv] += 1
        self.stats[f"{kind}_accepted"] += 1
        day, t = self._day(world), world.now.timestamp()
        self._earned_today[(drv, day)] = self._earned_today.get((drv, day), 0) + coins
        self.ledger.earn(f"nudge:{kind}:{drv}:{t:.0f}", drv, t, day, coins, f"nudge_{kind}", why)
        return True

    def rush_hours(self, world: World) -> np.ndarray | None:
        """(n_s, 24) bool: open hours in the top `rush_quantile` of the station's habit."""
        fc = getattr(world.policy, "fc", None)
        if fc is None or not fc.days:
            return None
        day = self._day(world)
        if self._rush_day != day:
            rate = habit_rate(np.stack(fc.days, axis=1), fc.fp)
            h = np.arange(24)
            is_open = (world.open_h[:, None] <= h[None, :]) & (h[None, :] < world.close_h[:, None])
            rush = np.zeros_like(is_open)
            for s in range(rate.shape[0]):
                r = rate[s][is_open[s]]
                if r.size:
                    rush[s] = is_open[s] & (rate[s] >= np.quantile(r, self.np.rush_quantile))
            self._rush, self._rush_day = rush, day
        return self._rush

    # ----------------------------------------------------------------- hooks

    def alternative(self, world: World, drv: int, first: int, second: int) -> tuple[int, int]:
        """First station has no full pack, the second has one: offer the second (+coins)."""
        inv, full = world.inventory, world.full_soc
        is_open = world.open_mask()
        if not is_open[second] or any(world.soc[b] >= full for b in inv.ready[first]):
            return first, second
        if not any(world.soc[b] >= full for b in inv.ready[second]):
            return first, second
        if not self._may_ask(world, drv, self.np.alt_coins):
            return first, second
        why = "your usual station has no full pack; the nearest one does"
        if self._ask(world, drv, "alt", self.np.alt_coins, why):
            return second, first
        return first, second

    def early(self, world: World, candidates: np.ndarray) -> list[int]:
        """On-duty drivers close to their swap level, ahead of a rush at their station."""
        rush = self.rush_hours(world)
        if rush is None or candidates.size == 0:
            return []
        h1 = (int(world.local_hour(world.now)) + 1) % 24
        key = self._day(world) * 24 + h1
        home = world.drivers.home[candidates]
        hit = candidates[
            rush[home, h1] & ~rush[home, h1 - 1] & (self._asked_rush[candidates] != key)
        ]
        self._asked_rush[hit] = key
        out = []
        for drv in hit.tolist():
            s = int(world.drivers.home[drv])
            ready = sum(world.soc[b] >= world.full_soc for b in world.inventory.ready[s])
            if ready < self.np.rush_min_ready or not world.open_mask()[s]:
                continue
            if not self._may_ask(world, drv, self.np.rush_coins):
                continue
            why = "swap now, before the rush at your station"
            if self._ask(world, drv, "rush", self.np.rush_coins, why):
                out.append(drv)
        return out

    def summary(self, world: World, days: float) -> dict:
        issued = sum(v for v in self._earned_today.values())
        n_d = world.drivers.n
        return self.stats | {
            "coins_issued": issued,
            "coins_per_driver_day": round(issued / max(n_d * days, 1e-9), 3),
            "drivers_asked": int((self.offered > 0).sum()),
            "mean_true_willingness": round(float(self.willing.mean()), 3),
        }
