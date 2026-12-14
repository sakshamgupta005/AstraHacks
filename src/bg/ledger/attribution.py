"""Attribution: split each interval's wear into unavoidable and avoidable-by-reason.

For every interval we price the wear twice with the same estimator: once for what actually
happened, once for a reference behaviour over the same interval (a counterfactual).
Avoidable = actual - reference, split into reason codes by changing one thing at a time,
so the parts always add up exactly: unavoidable + sum(reasons) = total.

Bucket    Reference behaviour                               Reasons (owner)
road      same km, rated Wh/km                              OVERLOAD (driver)
          (SoC never below 20 %: DEEP_DISCHARGE, only if    DEEP_DISCHARGE (driver)
          `ledger.estimator.cyc_dod_enabled`; off, so 0)
charger   pack no hotter than max(cool-down, ambient +      HOT_CHARGE (shop),
          normal self-heating), standard C-rate             FAST_CHARGE (policy)
shelf     same dwell at plain ambient (no shop heat; a     HOT_SHELF (shop),
          pack just off a charger may still carry its
          normal, decaying charge heat);
          after a grace period, waiting at storage SoC      FULL_DWELL (policy)
          instead of full
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bg.common.config import Params
from bg.ledger.estimator import EstimatorParams, calendar_fade, cycle_fade, dod_factor

BUCKET_ROAD, BUCKET_CHARGER, BUCKET_SHELF = 0, 1, 2
BUCKETS = ("road", "charger", "shelf")

REASONS = ("DEEP_DISCHARGE", "OVERLOAD", "HOT_CHARGE", "FAST_CHARGE", "HOT_SHELF", "FULL_DWELL")
R_DEEP, R_OVER, R_HOT_CHG, R_FAST, R_HOT_SHELF, R_FULL = range(6)
REASON_OWNER = ("driver", "driver", "shop", "policy", "shop", "policy")
UNAVOIDABLE = "UNAVOIDABLE"
OWNER_ENV = "environment"

FIXES = {
    "DEEP_DISCHARGE": "drivers run packs below 20 % before swapping",
    "OVERLOAD": "vehicles draw more than the rated Wh/km (overloading)",
    "HOT_CHARGE": "packs charge hotter than normal: plugged in hot or a hot charging area",
    "FAST_CHARGE": "packs charged above the standard C-rate",
    "HOT_SHELF": "packs wait on a shelf hotter than the outside air (shop heat)",
    "FULL_DWELL": "packs sit at full charge for hours before handout",
}


@dataclass(frozen=True)
class ReferenceParams:
    min_soc: float
    cooldown_c: float
    self_heat_c: float
    std_c_rate: float
    full_soc: float
    grace_s: float
    storage_soc: float
    cooling_tau_s: float
    residual_window_s: float

    @classmethod
    def from_params(cls, p: Params) -> ReferenceParams:
        r = "ledger.reference."
        return cls(
            min_soc=p(r + "min_soc_pct"),
            cooldown_c=p(r + "cooldown_threshold_c"),
            self_heat_c=p(r + "charge_self_heat_c"),
            std_c_rate=p(r + "standard_c_rate"),
            full_soc=p(r + "full_soc_pct"),
            grace_s=p(r + "full_dwell_grace_h") * 3600.0,
            storage_soc=p(r + "storage_soc_pct"),
            cooling_tau_s=p(r + "cooling_tau_h") * 3600.0,
            residual_window_s=p(r + "residual_heat_window_h") * 3600.0,
        )


@dataclass
class Intervals:
    """One row per interval between two consecutive samples of a battery (all arrays)."""

    bucket: np.ndarray  # int, from the state at the interval start
    dt_s: np.ndarray
    temp_c: np.ndarray  # mean pack temperature over the interval
    soc0: np.ndarray
    soc1: np.ndarray
    ah: np.ndarray  # Ah through the cells (>= 0)
    load_ratio: np.ndarray  # road: observed Wh/km / rated Wh/km (1.0 if unknown)
    ambient_c: np.ndarray
    full_for_s: np.ndarray  # shelf: how long the pack has been sitting full (0 if not)
    off_charger_s: np.ndarray  # shelf: time since it came off a charger (inf if unknown)
    age_days: np.ndarray


@dataclass
class Attribution:
    total: np.ndarray
    unavoidable: np.ndarray
    parts: np.ndarray  # (n, len(REASONS)), all >= 0

    @property
    def avoidable(self) -> np.ndarray:
        return self.parts.sum(axis=1)


def attribute(iv: Intervals, ep: EstimatorParams, rp: ReferenceParams, cap_ah: float):
    n = iv.bucket.shape[0]
    parts = np.zeros((n, len(REASONS)))
    total = np.zeros(n)
    dt_days = iv.dt_s / 86400.0
    dt_h = np.maximum(iv.dt_s / 3600.0, 1e-9)
    s_mid = (iv.soc0 + iv.soc1) / 2.0
    c_rate = iv.ah / dt_h / cap_ah

    def cal(t, s):
        return calendar_fade(ep, t, s, dt_days, iv.age_days)

    def fd(s0, s1):
        return (dod_factor(ep, s0) + dod_factor(ep, s1)) / 2.0

    # ---- road
    m = iv.bucket == BUCKET_ROAD
    if m.any():
        t, ah, c = iv.temp_c[m], iv.ah[m], c_rate[m]
        f_act = fd(iv.soc0[m], iv.soc1[m])
        f_ref = fd(np.maximum(iv.soc0[m], rp.min_soc), np.maximum(iv.soc1[m], rp.min_soc))
        load = np.maximum(iv.load_ratio[m], 1.0)
        age = iv.age_days[m]
        cyc_act = cycle_fade(ep, t, f_act, ah, c, cap_ah, age)
        cyc_shallow = cycle_fade(ep, t, f_ref, ah, c, cap_ah, age)
        cyc_ref = cycle_fade(ep, t, f_ref, ah / load, c / load, cap_ah, age)
        c_all = cal(iv.temp_c, s_mid)[m]
        parts[m, R_DEEP] = cyc_act - cyc_shallow
        parts[m, R_OVER] = cyc_shallow - cyc_ref
        total[m] = c_all + cyc_act

    # ---- charger
    m = iv.bucket == BUCKET_CHARGER
    if m.any():
        t, ah, c = iv.temp_c[m], iv.ah[m], c_rate[m]
        s = s_mid[m]
        f = fd(iv.soc0[m], iv.soc1[m])
        c_ref = np.minimum(c, rp.std_c_rate)
        t_ref = np.minimum(t, np.maximum(rp.cooldown_c, iv.ambient_c[m] + rp.self_heat_c))
        age = iv.age_days[m]
        d = dt_days[m]

        def w(tt, cc):
            return calendar_fade(ep, tt, s, d, age) + cycle_fade(ep, tt, f, ah, cc, cap_ah, age)

        w_act, w_cref, w_ref = w(t, c), w(t, c_ref), w(t_ref, c_ref)
        parts[m, R_FAST] = w_act - w_cref
        parts[m, R_HOT_CHG] = w_cref - w_ref
        total[m] = w_act

    # ---- shelf
    m = iv.bucket == BUCKET_SHELF
    if m.any():
        t, s = iv.temp_c[m], s_mid[m]
        # Normal residual heat from charging decays with the pack's cooling time constant;
        # only heat beyond ambient + that allowance is the shop's.
        since = iv.off_charger_s[m]
        residual = np.where(
            since <= rp.residual_window_s,
            rp.self_heat_c * np.exp(-np.minimum(since, rp.residual_window_s) / rp.cooling_tau_s),
            0.0,
        )
        t_ref = np.minimum(t, iv.ambient_c[m] + residual)
        sitting_full = (s >= rp.full_soc) & (iv.full_for_s[m] > rp.grace_s)
        s_ref = np.where(sitting_full, np.minimum(s, rp.storage_soc), s)
        age, d = iv.age_days[m], dt_days[m]
        w_act = calendar_fade(ep, t, s, d, age)
        w_cool = calendar_fade(ep, t_ref, s, d, age)
        w_ref = calendar_fade(ep, t_ref, s_ref, d, age)
        parts[m, R_HOT_SHELF] = w_act - w_cool
        parts[m, R_FULL] = w_cool - w_ref
        total[m] = w_act

    # Monotone forms make every part >= 0; clip float noise so "avoidable = max(0, ...)".
    np.maximum(parts, 0.0, out=parts)
    return Attribution(total=total, unavoidable=total - parts.sum(axis=1), parts=parts)
