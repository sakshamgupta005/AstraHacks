"""Brain rules that are pure functions (unit-testable without a world).

Every constant below is an ASSUMPTION (labelled), except the Schimpe 2018 low-temperature
constants, which are read from `config/params.yaml` `aging.cycle_low_t.*` (published values;
the same constants the simulator's truth uses, so B5 is not an independent check).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from bg.ledger.estimator import EstimatorParams, calendar_fade

RG = 8.314


@dataclass(frozen=True)
class Costs:
    """Money assumptions for B3 (all labelled ASSUMPTION; mentor questions)."""

    stockout_rupees: float = 60.0  # ASSUMPTION: one driver short of a pack, isolated station (mid)
    alt_discount: float = 1 / 3  # ASSUMPTION: share of that cost when an alternative is near
    alt_radius_km: float = 2.0  # ASSUMPTION: "easy reach" for a driver
    alt_min_full: int = 3  # nudge._route strain is 0 for one pack when margin >= k+1: 3 full
    pack_rupees: float = 20000.0  # ASSUMPTION: ledger.money.pack_cost_rupees (mid)
    eol_points: float = 20.0  # replaced at 80 % SoH
    age_days: float = 365.0  # ASSUMPTION: typical pack age (Guardian has no per-pack age)
    low_soc: float = 20.0  # typical return charge (params drivers.swap_threshold_soc_mean)
    max_hold_h: float = 12.0  # ASSUMPTION: the plan is revised at least this often


Q_CAP = 0.995


def hold_cost_per_hour(ep: EstimatorParams, temp_c: float, c: Costs) -> float:
    """INR for one pack sitting full instead of at its return charge for one hour, from
    Guardian's own wear estimator (ledger, observable inputs)."""
    d = calendar_fade(ep, temp_c, 100.0, 1 / 24, c.age_days) - calendar_fade(
        ep, temp_c, c.low_soc, 1 / 24, c.age_days
    )
    return float(d) * c.pack_rupees / c.eol_points


def critical_fractile(cu: float, co: float) -> float:
    """B3: q* = Cu / (Cu + Co), unclipped."""
    return cu / (cu + max(co, 0.0)) if cu > 0 else 0.0


def newsvendor_q(stockout: float, hold_hour: float, hours_held: float) -> float:
    """B3: critical fractile with Co = holding cost over the hours the extra pack sits full,
    clipped to [0.5, Q_CAP]."""
    return float(np.clip(critical_fractile(stockout, hold_hour * hours_held), 0.5, Q_CAP))


def hours_until_used(rates: np.ndarray, n: float, cap_h: float) -> float:
    """Hours until cumulative forecast demand (packs per hour ahead) reaches the n-th pack;
    cap_h if not reached (the plan is revised by then)."""
    cum = np.cumsum(rates)
    k = int(np.searchsorted(cum, n))
    if k >= len(rates) or n <= 0:
        return cap_h if n > 0 else 0.0
    prev = cum[k - 1] if k else 0.0
    frac = (n - prev) / rates[k] if rates[k] > 0 else 1.0
    return float(min(k + frac, cap_h))


def km(lat0: float, lon0: float, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Great-circle km (registered station coordinates are observable)."""
    p0, p = np.radians(lat0), np.radians(lat)
    d = np.sin((p - p0) / 2) ** 2 + np.cos(p0) * np.cos(p) * np.sin(np.radians(lon - lon0) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(d))


@dataclass(frozen=True)
class LowT:
    """Schimpe 2018 Eq. 18 low-temperature (plating) cycle term, relative form."""

    ea: float
    t_ref_k: float = 298.15

    def factor(self, temp_c: float) -> float:
        """k_LowT(T) / k_LowT(25 C): grows when colder."""
        t = temp_c + 273.15
        return math.exp(self.ea / RG * (1.0 / t - 1.0 / self.t_ref_k))


def cold_decision(
    amb_c: float,
    pack_c: float,
    lowt: LowT,
    cold_below: float = 15.0,
    warm_margin: float = 3.0,
    min_gain: float = 1.25,
) -> str | None:
    """B5: charge a returned pack now while it is still warm, if it is cold outside and
    charging it later at ambient would raise the plating term by at least `min_gain` x.
    Returns CHARGE_WARM, HOLD_COLD (cold, but the gain is too small) or None."""
    if amb_c >= cold_below:
        return None
    if pack_c - amb_c < warm_margin:
        return "HOLD_COLD"
    gain = lowt.factor(amb_c) / lowt.factor(pack_c)
    return "CHARGE_WARM" if gain >= min_gain else "HOLD_COLD"


def heat_hold(
    amb_c: float,
    local_hour: float,
    hot_above: float = 35.0,
    hours: tuple[float, float] = (11.0, 17.0),
) -> bool:
    """B6: True in the hottest hours, when a pack that is not needed should not be sitting
    full (the shield re-adds any charge the floor needs)."""
    return amb_c >= hot_above and hours[0] <= local_hour < hours[1]


def drifted(resid: list[float], band: float, n: int = 3) -> bool:
    """B1: the last n hourly residuals all above the calibrated band: the forecast is off."""
    return len(resid) >= n and all(r > band for r in resid[-n:])


def stale(
    minutes_since_swap: float,
    expected_packs: float,
    gap_min: float = 90.0,
    min_expected: float = 4.0,
) -> bool:
    """B1: no swap record for gap_min while the forecast expected min_expected packs."""
    return minutes_since_swap >= gap_min and expected_packs >= min_expected


@dataclass(frozen=True)
class Tariff:
    """B11 hook: INR per kWh by local hour. Default flat (Delhi EV tariff today is a flat
    energy charge; time-of-day pricing is not confirmed). No saving is claimed."""

    flat: float = 9.0  # ASSUMPTION (docs/sim_design.md)
    by_hour: tuple[float, ...] | None = None

    def price(self, local_hour: float) -> float:
        return self.by_hour[int(local_hour) % 24] if self.by_hour else self.flat
