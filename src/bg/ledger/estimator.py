"""Wear estimator: capacity fade from observable telemetry only.

Inputs are things a real fleet sees: SoC, pack temperature, Ah throughput (from SoC change),
C-rate, elapsed time and pack age. It never reads the simulator's hidden state, and it has
its own parameters (`ledger.estimator.*`): simpler forms, values perturbed from the truth
(see docs/decisions/004-independent-wear-estimator.md).

Calendar:  k = k_cal * e^{a (T-25)} * (f0 + (1-f0) SoC/100)
           dQ = k * dt_days / (2 sqrt(age_days))
           (rate-based increment of Q = k sqrt(t) in real time, the form of Schimpe et al.
           2018 Eq. 24; stateless, so windows replay)
Cycle:     dQ = k_cyc * FEC * e^{b (T-25)} * (1 + s max(0, C - C_ref)) * sqrt(A_ref/age) * f_DoD
           FEC = Ah / (2 capacity). sqrt(A_ref/age): cycle fade grows ~ sqrt(throughput) and
           throughput ~ age (assumed), so a young pack wears faster per cycle.
           f_DoD = 1 + x * clip((S_low - SoC)/S_low, 0, 1) only if `cyc_dod_enabled`; it is
           OFF by default: in the truth model's source (Schimpe et al. 2018) depth of
           discharge is not an ageing driver.

All functions are vectorised and monotone: hotter -> more fade; higher SoC -> more calendar
fade; more Ah / higher C-rate -> more cycle fade.
Fade is in percentage points of SoH.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bg.common.config import Params

T_REF_C = 25.0


@dataclass(frozen=True)
class EstimatorParams:
    cal_k: float
    cal_a: float
    cal_f0: float
    cyc_k: float
    cyc_b: float
    cyc_ref_c: float
    cyc_slope: float
    low_soc: float
    low_soc_extra: float
    min_age_days: float
    cyc_ref_age_days: float
    dod_enabled: bool

    @classmethod
    def from_params(cls, p: Params) -> EstimatorParams:
        e = "ledger.estimator."
        return cls(
            cal_k=p(e + "cal_k_pct_per_sqrt_day"),
            cal_a=p(e + "cal_temp_coeff_per_c"),
            cal_f0=p(e + "cal_soc_factor_at_0"),
            cyc_k=p(e + "cyc_k_pct_per_fec"),
            cyc_b=p(e + "cyc_temp_coeff_per_c"),
            cyc_ref_c=p(e + "cyc_ref_c_rate"),
            cyc_slope=p(e + "cyc_c_rate_slope"),
            low_soc=p(e + "cyc_low_soc_pct"),
            low_soc_extra=p(e + "cyc_low_soc_extra"),
            min_age_days=p(e + "min_age_days"),
            cyc_ref_age_days=p(e + "cyc_ref_age_days"),
            dod_enabled=bool(p(e + "cyc_dod_enabled")),
        )


def calendar_k(ep: EstimatorParams, temp_c, soc) -> np.ndarray:
    """Calendar rate constant k(T, SoC) in % SoH / sqrt(day)."""
    f_soc = ep.cal_f0 + (1.0 - ep.cal_f0) * np.clip(soc, 0.0, 100.0) / 100.0
    return ep.cal_k * np.exp(ep.cal_a * (np.asarray(temp_c) - T_REF_C)) * f_soc


def calendar_fade(ep: EstimatorParams, temp_c, soc, dt_days, age_days) -> np.ndarray:
    """Rate-based increment of Q = k sqrt(t): dQ = k dt / (2 sqrt(age)), stateless."""
    age = np.maximum(age_days, ep.min_age_days)
    return calendar_k(ep, temp_c, soc) * np.asarray(dt_days) / (2.0 * np.sqrt(age))


def dod_factor(ep: EstimatorParams, soc) -> np.ndarray:
    if not ep.dod_enabled:
        return np.ones_like(np.asarray(soc, dtype=float))
    return 1.0 + ep.low_soc_extra * np.clip((ep.low_soc - np.asarray(soc)) / ep.low_soc, 0, 1)


def cycle_fade(
    ep: EstimatorParams, temp_c, f_dod, ah, c_rate, capacity_ah: float, age_days
) -> np.ndarray:
    """`f_dod` is passed in (already averaged over the interval) so callers can swap it for
    a reference value in counterfactuals."""
    fec = np.asarray(ah) / (2.0 * capacity_ah)
    f_c = 1.0 + ep.cyc_slope * np.maximum(0.0, np.asarray(c_rate) - ep.cyc_ref_c)
    f_t = np.exp(ep.cyc_b * (np.asarray(temp_c) - T_REF_C))
    f_age = np.sqrt(ep.cyc_ref_age_days / np.maximum(age_days, ep.min_age_days))
    return ep.cyc_k * fec * f_t * f_c * f_age * f_dod
