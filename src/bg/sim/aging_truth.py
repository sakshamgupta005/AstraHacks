"""Hidden ground-truth degradation model.

The Day 2 ledger must NEVER import this module: it estimates wear from telemetry only,
and we then compare its estimate against this truth.

Capacity loss is in percentage points of SoH.

Calendar:  Q_cal = k(T, SoC) * sqrt(t_days)
           k = k_ref * exp(-Ea/R * (1/T - 1/T_ref)) * f(SoC),  f linear from f0 at 0 % to 1 at 100 %
           integrated with the equivalent-time method so k may change every step:
           t_eq = (Q/k)^2,  dQ = k * (sqrt(t_eq + dt) - sqrt(t_eq))
Cycle:     dQ_cyc = k_cyc * dFEC * f_C(|C|) * f_DoD(SoC) * f_T(T)
           dFEC = |I| dt / (2 * capacity_Ah)   (one FEC = one full discharge + one full charge)

Every increment is also booked to a bucket by battery state at that moment:
road (ON_VEHICLE), charger (CHARGING), shelf (ON_SHELF / COOLING / FAULT).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from bg.common.config import Params

BUCKET_ROAD, BUCKET_CHARGER, BUCKET_SHELF = 0, 1, 2
BUCKET_NAMES = ("road", "charger", "shelf")
SECONDS_PER_DAY = 86400.0


@dataclass(frozen=True)
class AgingParams:
    r: float
    cal_k_ref: float
    cal_t_ref_k: float
    cal_ea: float
    cal_soc_f0: float
    cyc_k: float
    cyc_t_ref_k: float
    cyc_ea: float
    cyc_ref_c: float
    cyc_c_slope: float
    cyc_low_soc: float
    cyc_low_soc_extra: float

    @classmethod
    def from_params(cls, p: Params) -> AgingParams:
        return cls(
            r=p("aging.gas_constant"),
            cal_k_ref=p("aging.calendar.k_ref_pct_per_sqrt_day"),
            cal_t_ref_k=p("aging.calendar.t_ref_c") + 273.15,
            cal_ea=p("aging.calendar.ea_j_per_mol"),
            cal_soc_f0=p("aging.calendar.soc_factor_at_0"),
            cyc_k=p("aging.cycle.k_pct_per_fec"),
            cyc_t_ref_k=p("aging.cycle.t_ref_c") + 273.15,
            cyc_ea=p("aging.cycle.ea_j_per_mol"),
            cyc_ref_c=p("aging.cycle.ref_c_rate"),
            cyc_c_slope=p("aging.cycle.c_rate_slope"),
            cyc_low_soc=p("aging.cycle.low_soc_threshold_pct"),
            cyc_low_soc_extra=p("aging.cycle.low_soc_extra_factor"),
        )


def _arrhenius(temp_c: np.ndarray, ea: float, r: float, t_ref_k: float) -> np.ndarray:
    return np.exp(-ea / r * (1.0 / (temp_c + 273.15) - 1.0 / t_ref_k))


def calendar_rate(temp_c: np.ndarray, soc: np.ndarray, ap: AgingParams) -> np.ndarray:
    """k in % SoH per sqrt(day)."""
    f_soc = ap.cal_soc_f0 + (1.0 - ap.cal_soc_f0) * np.clip(soc, 0, 100) / 100.0
    return ap.cal_k_ref * _arrhenius(temp_c, ap.cal_ea, ap.r, ap.cal_t_ref_k) * f_soc


def cycle_stress(
    temp_c: np.ndarray, soc: np.ndarray, c_rate: np.ndarray, ap: AgingParams
) -> np.ndarray:
    f_c = 1.0 + ap.cyc_c_slope * np.maximum(0.0, c_rate - ap.cyc_ref_c)
    f_dod = 1.0 + ap.cyc_low_soc_extra * np.clip((ap.cyc_low_soc - soc) / ap.cyc_low_soc, 0, 1)
    f_t = _arrhenius(temp_c, ap.cyc_ea, ap.r, ap.cyc_t_ref_k)
    return f_c * f_dod * f_t


class AgingTruth:
    """Per-battery true capacity loss, total and by bucket."""

    def __init__(self, ap: AgingParams, prior_cal_loss: np.ndarray, prior_cyc_loss: np.ndarray):
        n = prior_cal_loss.shape[0]
        self.ap = ap
        self.prior_cal = prior_cal_loss.astype(float).copy()
        self.prior_cyc = prior_cyc_loss.astype(float).copy()
        # Loss accrued during the simulation, by bucket: shape (3, n)
        self.cal_by_bucket = np.zeros((3, n))
        self.cyc_by_bucket = np.zeros((3, n))
        self._idx = np.arange(n)

    @property
    def cal_total(self) -> np.ndarray:
        return self.prior_cal + self.cal_by_bucket.sum(axis=0)

    @property
    def total_loss(self) -> np.ndarray:
        return self.cal_total + self.prior_cyc + self.cyc_by_bucket.sum(axis=0)

    def step(
        self,
        temp_c: np.ndarray,
        soc: np.ndarray,
        current_a: np.ndarray,
        bucket: np.ndarray,
        dt_s: float,
        capacity_ah: float,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Advance all batteries by dt. Returns (d_cal, d_cyc) for this step."""
        dt_days = dt_s / SECONDS_PER_DAY
        k = calendar_rate(temp_c, soc, self.ap)
        t_eq = (self.cal_total / k) ** 2
        d_cal = k * (np.sqrt(t_eq + dt_days) - np.sqrt(t_eq))

        i_abs = np.abs(current_a)
        d_fec = i_abs * dt_s / 3600.0 / (2.0 * capacity_ah)
        c_rate = i_abs / capacity_ah
        d_cyc = self.ap.cyc_k * d_fec * cycle_stress(temp_c, soc, c_rate, self.ap)

        self.cal_by_bucket[bucket, self._idx] += d_cal
        self.cyc_by_bucket[bucket, self._idx] += d_cyc
        return d_cal, d_cyc

    def snapshot(self, path: Path, battery_ids: list[str], sim_ts_iso: str) -> None:
        """Write truth to an .npz file (never to the DB the ledger reads)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path,
            sim_ts=np.array(sim_ts_iso),
            battery_id=np.array(battery_ids),
            prior_cal=self.prior_cal,
            prior_cyc=self.prior_cyc,
            cal_by_bucket=self.cal_by_bucket,
            cyc_by_bucket=self.cyc_by_bucket,
            bucket_names=np.array(BUCKET_NAMES),
        )
