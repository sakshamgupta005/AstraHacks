"""Shop bots (one partner shop per station): hidden traits and daily availability.

Economics (sources: economics.*): the shop earns ~INR 55 per swap and pays for the
electricity it uses (~INR 9/kWh, assumption); it holds ~25 pairs and runs ~12 h/day. Shops
plug in returned packs after a delay, follow the charging plan with some compliance, take
a lunch break or an occasional unannounced day off, and may only report problems at their
own station. A small planted share has fraud propensity: identities in the answer key only.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from bg.sim.v2.sources import S


@dataclass
class Shops:
    open_jitter_h: np.ndarray  # sd of daily opening/closing variation
    lunch: np.ndarray  # takes a lunch break
    lunch_start_h: np.ndarray
    lunch_len_h: np.ndarray
    plugin_delay_s: np.ndarray  # mean delay before a returned pack is plugged in
    compliance: np.ndarray  # share of charging-plan commands followed
    stock_mult: np.ndarray  # stock level relative to demand
    fraud: np.ndarray  # planted (answer key only)
    reports: list[dict] = field(default_factory=list)
    # today's draws (refreshed each local day)
    day: int = -1
    closed_today: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    open_shift_h: np.ndarray = field(default_factory=lambda: np.zeros(0))
    close_shift_h: np.ndarray = field(default_factory=lambda: np.zeros(0))

    @property
    def n(self) -> int:
        return self.lunch.size

    def new_day(self, day: int, seed: int) -> None:
        rng = np.random.default_rng((seed, 7301, day))
        self.day = day
        self.closed_today = rng.random(self.n) < S("shops.closed_day_prob")
        self.open_shift_h = rng.normal(0.0, 1.0, self.n) * self.open_jitter_h
        self.close_shift_h = rng.normal(0.0, 1.0, self.n) * self.open_jitter_h

    def available(self, h: float, open_h: np.ndarray, close_h: np.ndarray, is24: np.ndarray):
        """Per station: is the shop staffed at local hour h today?"""
        o = np.where(is24, 0.0, open_h + self.open_shift_h)
        c = np.where(is24, 24.0, close_h + self.close_shift_h)
        m = (o <= h) & (h < c) & ~self.closed_today
        at_lunch = (
            self.lunch & (h >= self.lunch_start_h) & (h < self.lunch_start_h + self.lunch_len_h)
        )
        return m & ~(at_lunch & ~is24)

    def report(self, shop: int, station: int, kind: str, ts: str, detail: str = "") -> None:
        """A shop may only report problems at its own station."""
        if shop != station:
            raise PermissionError(f"shop {shop} may only report on its own station")
        self.reports.append({"ts": ts, "station": station, "kind": kind, "detail": detail})


def build_shops(n: int, seed: int) -> Shops:
    rng = np.random.default_rng((seed, 7300))
    fraud = np.zeros(n, dtype=bool)
    k = int(round(S("shops.fraud_share") * n))
    if k:
        fraud[rng.choice(n, size=k, replace=False)] = True
    s = Shops(
        open_jitter_h=np.full(n, S("shops.open_jitter_min") / 60.0) * rng.uniform(0.3, 1.5, n),
        lunch=rng.random(n) < S("shops.lunch_break_share"),
        lunch_start_h=rng.uniform(13.0, 14.5, n),
        lunch_len_h=rng.uniform(0.5, 1.0, n),
        plugin_delay_s=rng.exponential(S("shops.plugin_delay_min_mean") * 60.0, n),
        compliance=np.where(fraud, 0.5, rng.uniform(0.85, 1.0, n)),
        stock_mult=np.clip(rng.normal(1.0, S("shops.stock_cv"), n), 0.5, 1.6),
        fraud=fraud,
    )
    s.new_day(0, seed)
    return s
