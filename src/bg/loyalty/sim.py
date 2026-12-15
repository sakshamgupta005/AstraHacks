"""Loyalty behaviour in the simulator: intent pings, off-peak shifting, coins, redemptions.

Hooks called by `World` (all on their own random streams, so runs with and without the
loyalty loop see the same drivers, common random numbers):
- `tick`: drivers who adopted intents ping "I'll swap at X around T" when their pack has
  <= `intent_max_lead_min` left; intents past their window expire as no-shows.
- `defer`: a willing driver due to swap in a busy hour waits (<= 1 h) for a low-demand hour.
- `route`: a driver with an intent goes to X if they mean to keep it, elsewhere if not.
- `on_swap`: settle the intent, pay off-peak coins, maybe redeem an offer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from bg.common.config import Params
from bg.forecast.model import DriverIntent, habit_rate
from bg.loyalty.rules import (
    CoinLedger,
    LoyaltyParams,
    affordable_offer,
    intent_outcome,
    reliability,
)

if TYPE_CHECKING:
    from datetime import datetime

    from bg.sim.world import World


@dataclass
class Intent:
    station: int
    expected_ts: float
    created_ts: float
    keep: bool  # the driver means to keep it


class LoyaltySim:
    def __init__(
        self,
        world: World,
        params: Params,
        adoption: float,
        offpeak_share: float,
        honour_rate: float | None = None,
    ):
        self.lp = LoyaltyParams.from_params(params)
        self.forecast_weight = float(params("loyalty.intent_forecast_weight"))
        self.honour = self.lp.honour_rate if honour_rate is None else float(honour_rate)
        d = world.drivers
        rng = np.random.default_rng((world.seed, 9101))
        self.adopt = rng.random(d.n) < adoption
        self.flex = rng.random(d.n) < offpeak_share
        self._rng = np.random.default_rng((world.seed, 9102))
        pack_wh = float(params("battery.nominal_kwh")) * 1000.0
        self.drain = d.avg_speed_kmh * d.wh_per_km / pack_wh * 100.0  # %/h while driving
        self.ledger = CoinLedger(self.lp.daily_cap)
        self.intents: dict[int, Intent] = {}
        self.made = np.zeros(d.n)
        self.kept = np.zeros(d.n)
        self.deferred = np.zeros(d.n, dtype=bool)
        self.n_shifts = 0
        self.n_noshow = 0
        self.redemptions: list[dict] = []
        self._next_tick = -np.inf
        self._low: np.ndarray | None = None  # (n_s, 24) low-demand hours
        self._low_day: int | None = None
        self._odo_day0 = world.odo.copy()
        self._day: int | None = None
        # gentle badge: energy per km at or below the segment's quantile
        q = np.zeros(d.n, dtype=bool)
        for seg in np.unique(d.segment):
            m = d.segment == seg
            q[m] = d.wh_per_km[m] <= np.quantile(d.wh_per_km[m], self.lp.gentle_quantile)
        self.gentle = q

    # ------------------------------------------------------------------ helpers

    def _day_of(self, world: World, now: datetime) -> int:
        return int((now + world.tz).timestamp() // 86400)

    def low_demand(self, world: World, now: datetime) -> np.ndarray | None:
        """(n_s, 24) bool: hours the scheduler's forecast marks low-demand (open hours at or
        below the `offpeak_quantile` of the station's open-hour habit rate)."""
        fc = getattr(world.policy, "fc", None)
        if fc is None or not fc.days:
            return None
        day = self._day_of(world, now)
        if self._low_day != day:
            rate = habit_rate(np.stack(fc.days, axis=1), fc.fp)
            h = np.arange(24)
            is_open = (world.open_h[:, None] <= h[None, :]) & (h[None, :] < world.close_h[:, None])
            low = np.zeros_like(is_open)
            for s in range(rate.shape[0]):
                r = rate[s][is_open[s]]
                if r.size:
                    low[s] = is_open[s] & (rate[s] <= np.quantile(r, self.lp.offpeak_quantile))
            self._low, self._low_day = low, day
        return self._low

    # ------------------------------------------------------------------ hooks

    def tick(self, world: World, now: datetime) -> None:
        t = now.timestamp()
        if t < self._next_tick:
            return
        self._next_tick = t + 60.0
        day = self._day_of(world, now)
        if self._day is None:
            self._day = day
        if day != self._day:  # gentle-driving badge for yesterday's drivers
            drove = world.odo - self._odo_day0 > 1.0
            for drv in np.nonzero(drove & self.gentle)[0]:
                self.ledger.earn(
                    f"gentle:{drv}:{self._day}",
                    int(drv),
                    t,
                    self._day,
                    self.lp.gentle_coins,
                    "gentle",
                    "gentle-driving badge (cosmetic)",
                )
            self._odo_day0 = world.odo.copy()
            self._day = day
        for drv, it in list(self.intents.items()):  # no-shows
            if t > it.expected_ts + self.lp.window_s:
                self._settle(int(drv), it, None, t, day)
        soc = world.soc[world.driver_batt]
        lead_h = (soc - world.drivers.threshold_soc) / np.maximum(self.drain, 1e-6)
        cand = np.nonzero(
            self.adopt
            & world._on_duty()
            & (lead_h * 3600.0 <= self.lp.max_lead_s)
            & (lead_h * 3600.0 >= self.lp.min_lead_s)
        )[0]
        for drv in cand:
            if drv in self.intents:
                continue
            home = int(world.drivers.home[drv])
            self.intents[int(drv)] = Intent(
                station=home,
                expected_ts=t + float(lead_h[drv]) * 3600.0,
                created_ts=t,
                keep=bool(self._rng.random() < self.honour),
            )

    def defer(self, world: World, drv: int, now: datetime) -> float:
        """Seconds a willing driver waits for a low-demand hour (0 = swap now)."""
        if not self.flex[drv] or self.deferred[drv]:
            return 0.0
        low = self.low_demand(world, now)
        if low is None:
            return 0.0
        s = int(world.drivers.home[drv])
        lh = world.local_hour(now)
        h = int(lh) % 24
        if low[s, h] or not low[s, (h + 1) % 24]:
            return 0.0
        wait_h = min(float(np.ceil(lh) - lh) or 1.0, self.lp.shift_max_h)
        soc = float(world.soc[world.driver_batt[drv]])
        if soc - self.drain[drv] * wait_h < self.lp.offpeak_min_soc:
            return 0.0
        self.deferred[drv] = True
        self.n_shifts += 1
        return wait_h * 3600.0 + 1.0

    def route(self, drv: int, first: int, second: int) -> tuple[int, int]:
        it = self.intents.get(drv)
        if it is None:
            return first, second
        other = second if first == it.station else first
        return (it.station, other) if it.keep else (other, it.station)

    def on_swap(self, world: World, drv: int, s: int, now: datetime) -> None:
        t = now.timestamp()
        day = self._day_of(world, now)
        self.deferred[drv] = False
        it = self.intents.get(drv)
        if it is not None:
            self._settle(drv, it, s, t, day)
        low = self.low_demand(world, now)
        if low is not None and low[s, int(world.local_hour(now)) % 24]:
            self.ledger.earn(
                f"offpeak:{drv}:{t:.0f}",
                drv,
                t,
                day,
                self.lp.offpeak_coins,
                "offpeak",
                "swap in a low-demand hour at this station",
            )
        offer = affordable_offer(self.lp.offers, self.ledger.balance(drv))
        if offer and self._rng.random() < self.lp.redeem_prob:
            key = f"redeem:{drv}:{t:.0f}"
            if self.ledger.spend(key, drv, t, day, offer["coins"], offer["name"]):
                self.redemptions.append(
                    {
                        "station": s,
                        "driver": drv,
                        "offer": offer["name"],
                        "discount": offer["discount_rupees"],
                        "basket": offer["basket_rupees"],
                    }
                )

    def _settle(self, drv: int, it: Intent, s: int | None, t: float, day: int) -> None:
        del self.intents[drv]
        self.made[drv] += 1
        if s is None:
            self.n_noshow += 1
            return
        kept, coins, why = intent_outcome(it.station, it.expected_ts, it.created_ts, s, t, self.lp)
        if kept:
            self.kept[drv] += 1
            self.ledger.earn(f"intent:{drv}:{it.created_ts:.0f}", drv, t, day, coins, "intent", why)

    def forecast_intents(self, now: datetime) -> list[DriverIntent]:
        """Active intents for the forecast, each weighted by the driver's reliability."""
        t = now.timestamp()
        return [
            DriverIntent(
                station=it.station,
                expected_h=max(it.expected_ts - t, 0.0) / 3600.0,
                driver=drv,
                weight=self.forecast_weight
                * reliability(self.kept[drv], self.made[drv], self.lp.prior),
            )
            for drv, it in self.intents.items()
        ]

    def stats(self, world: World, days: float) -> dict:
        made = int(self.made.sum())
        n_d = world.drivers.n
        issued = self.ledger.issued()
        return {
            "adopters": int(self.adopt.sum()),
            "flexible": int(self.flex.sum()),
            "intents_settled": made,
            "intents_kept": int(self.kept.sum()),
            "intent_kept_rate": round(float(self.kept.sum()) / max(made, 1), 3),
            "intent_noshows": self.n_noshow,
            "offpeak_shifts": self.n_shifts,
            "coins_issued": issued,
            "coins_by_kind": self.ledger.issued_by_kind(),
            "coins_per_driver_day": round(issued / max(n_d * days, 1e-9), 3),
            "redemptions": len(self.redemptions),
            "partner_discount_rupees": sum(r["discount"] for r in self.redemptions),
            "partner_sales_rupees": sum(r["basket"] for r in self.redemptions),
        }
