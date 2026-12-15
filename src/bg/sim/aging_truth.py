"""Hidden ground-truth degradation model: Schimpe et al. 2018 (J. Electrochem. Soc. 165 A181).

The ledger must NEVER import this module: it estimates wear from telemetry only, and we
then compare its estimate against this truth.

Full model of the paper (LFP/graphite, Sony US26650FTC1, 3 Ah), Eq. 23 integrated in the
rate-based form of Eq. 24, per CELL:

  Q_loss = int k_Cal(T,SOC) d sqrt(tau)                      tau: calendar time [h]
         + int k_Cyc,HighT(T) d sqrt(phi_Tot)                phi_Tot: |Ah| throughput
         + int k_Cyc,LowT(T,I_Ch) d sqrt(phi_Ch)             phi_Ch: charge Ah
         + int k_Cyc,LowT,HighSOC(T,I_Ch,SOC) d phi_Ch

  k_Cal          = k_Cal,Ref exp(-Ea_Cal/Rg (1/T-1/T_Ref))
                   * [exp(alpha F/(Rg T_Ref) (Ua_Ref - Ua(SOC))) + k0]          Eq. 9
  k_Cyc,HighT    = k_ref exp(-Ea/Rg (1/T-1/T_Ref))                              Eq. 15
  k_Cyc,LowT     = k_ref exp(+Ea/Rg (1/T-1/T_Ref)) exp(beta (I_Ch-I_Ref)/C0)    Eq. 18
  k_Cyc,LowT,HS  = k_ref exp(+Ea/Rg (1/T-1/T_Ref)) exp(beta (I_Ch-I_Ref)/C0)
                   * (sgn(SOC-SOC_Ref)+1)/2                                     Eq. 21
  Ua(SOC): anode OCP, Eq. A1 with x_a(SOC) linear (Eq. A2, Table AI)

Eq. 9 note: the PDF text layout leaves it ambiguous whether +k0 sits inside the second
exponential. We put it outside ("an additional constant offset"): inside, exp(k0) would be
a constant factor indistinguishable from k_Cal,Ref, so k0 could not have been fitted.

Pack scaling (ADR 005): pack current and Ah are divided by `pack.cells_parallel` before
the model sees them; the result (a fraction of capacity) applies to the whole pack.
Outputs are in percentage points of SoH (fraction x 100).

Every increment is booked to a bucket by battery state at that moment:
road (ON_VEHICLE), charger (CHARGING), shelf (ON_SHELF / COOLING / FAULT).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from bg.common.config import Params

BUCKET_ROAD, BUCKET_CHARGER, BUCKET_SHELF = 0, 1, 2
BUCKET_NAMES = ("road", "charger", "shelf")
SECONDS_PER_HOUR = 3600.0


@dataclass(frozen=True)
class AgingParams:
    rg: float
    faraday: float
    t_ref_k: float
    cal_k_ref: float  # 1/sqrt(h)
    cal_ea: float
    alpha: float
    k0: float
    ua_ref: float
    xa_0: float
    xa_100: float
    ht_k_ref: float  # 1/sqrt(Ah)
    ht_ea: float
    lt_k_ref: float  # 1/sqrt(Ah)
    lt_ea: float
    lt_beta_h: float
    hs_k_ref: float  # 1/Ah
    hs_ea: float
    hs_beta_h: float
    hs_soc_ref: float  # %
    i_ch_ref_a: float
    c0_ah: float
    cells_parallel: float

    @classmethod
    def from_params(cls, p: Params) -> AgingParams:
        a = "aging."
        return cls(
            rg=p(a + "gas_constant"),
            faraday=p(a + "faraday_constant"),
            t_ref_k=p(a + "t_ref_k"),
            cal_k_ref=p(a + "calendar.k_ref_per_sqrt_h"),
            cal_ea=p(a + "calendar.ea_j_per_mol"),
            alpha=p(a + "calendar.alpha"),
            k0=p(a + "calendar.k0"),
            ua_ref=p(a + "calendar.ua_ref_v"),
            xa_0=p(a + "anode.x_at_soc0"),
            xa_100=p(a + "anode.x_at_soc100"),
            ht_k_ref=p(a + "cycle_high_t.k_ref_per_sqrt_ah"),
            ht_ea=p(a + "cycle_high_t.ea_j_per_mol"),
            lt_k_ref=p(a + "cycle_low_t.k_ref_per_sqrt_ah"),
            lt_ea=p(a + "cycle_low_t.ea_j_per_mol"),
            lt_beta_h=p(a + "cycle_low_t.beta_h"),
            hs_k_ref=p(a + "cycle_low_t_high_soc.k_ref_per_ah"),
            hs_ea=p(a + "cycle_low_t_high_soc.ea_j_per_mol"),
            hs_beta_h=p(a + "cycle_low_t_high_soc.beta_h"),
            hs_soc_ref=p(a + "cycle_low_t_high_soc.soc_ref_pct"),
            i_ch_ref_a=p(a + "i_ch_ref_a"),
            c0_ah=p(a + "c0_ah"),
            cells_parallel=p("pack.cells_parallel"),
        )


def anode_ocp(x: np.ndarray) -> np.ndarray:
    """Graphite anode open-circuit potential Ua(x_a) [V], Schimpe 2018 Eq. A1."""
    x = np.asarray(x, dtype=float)
    return (
        0.6379
        + 0.5416 * np.exp(-305.5309 * x)
        + 0.044 * np.tanh(-(x - 0.1958) / 0.1088)
        - 0.1978 * np.tanh((x - 1.0571) / 0.0854)
        - 0.6875 * np.tanh((x + 0.0117) / 0.0529)
        - 0.0175 * np.tanh((x - 0.5692) / 0.0875)
    )


def anode_ocp_at_soc(soc_pct: np.ndarray, ap: AgingParams) -> np.ndarray:
    """Ua(SOC) via Eq. A2: x_a linear in SOC between Table AI end points."""
    s = np.clip(np.asarray(soc_pct, dtype=float), 0.0, 100.0) / 100.0
    return anode_ocp(ap.xa_0 + s * (ap.xa_100 - ap.xa_0))


def _inv_t(temp_c) -> np.ndarray:
    return 1.0 / (np.asarray(temp_c, dtype=float) + 273.15)


def calendar_rate(temp_c, soc_pct, ap: AgingParams) -> np.ndarray:
    """k_Cal(T, SOC) in 1/sqrt(h) (fraction of capacity), Eq. 9."""
    f_t = np.exp(-ap.cal_ea / ap.rg * (_inv_t(temp_c) - 1.0 / ap.t_ref_k))
    tafel = np.exp(
        ap.alpha * ap.faraday / (ap.rg * ap.t_ref_k) * (ap.ua_ref - anode_ocp_at_soc(soc_pct, ap))
    )
    return ap.cal_k_ref * f_t * (tafel + ap.k0)


def cycle_rates(temp_c, soc_pct, i_ch_cell_a, ap: AgingParams):
    """(k_HighT [1/sqrt(Ah)], k_LowT [1/sqrt(Ah)], k_LowT,HighSOC [1/Ah]), Eqs. 15, 18, 21."""
    d = _inv_t(temp_c) - 1.0 / ap.t_ref_k
    di = (np.asarray(i_ch_cell_a, dtype=float) - ap.i_ch_ref_a) / ap.c0_ah
    k_ht = ap.ht_k_ref * np.exp(-ap.ht_ea / ap.rg * d)
    k_lt = ap.lt_k_ref * np.exp(ap.lt_ea / ap.rg * d) * np.exp(ap.lt_beta_h * di)
    step = (np.sign(np.asarray(soc_pct, dtype=float) - ap.hs_soc_ref) + 1.0) / 2.0
    k_hs = ap.hs_k_ref * np.exp(ap.hs_ea / ap.rg * d) * np.exp(ap.hs_beta_h * di) * step
    return k_ht, k_lt, k_hs


class AgingTruth:
    """Per-battery true capacity loss (% SoH points), total and by bucket.

    State per pack: calendar age tau [h] and per-cell throughput phi_Tot, phi_Ch [Ah], the
    integration variables of Eq. 24.
    """

    def __init__(
        self,
        ap: AgingParams,
        prior_cal_loss: np.ndarray,
        prior_cyc_loss: np.ndarray,
        age_h: np.ndarray,
        phi_tot_ah: np.ndarray,
        phi_ch_ah: np.ndarray,
    ):
        n = prior_cal_loss.shape[0]
        self.ap = ap
        self.prior_cal = prior_cal_loss.astype(float).copy()
        self.prior_cyc = prior_cyc_loss.astype(float).copy()
        self.tau = age_h.astype(float).copy()
        self.phi_tot = phi_tot_ah.astype(float).copy()
        self.phi_ch = phi_ch_ah.astype(float).copy()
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
        active: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Advance all packs by dt (pack current, > 0 discharging). Returns (d_cal, d_cyc)."""
        ap = self.ap
        dt_h = dt_s / SECONDS_PER_HOUR
        i_cell = np.asarray(current_a, dtype=float) / ap.cells_parallel
        i_ch = np.maximum(-i_cell, 0.0)
        d_tot = np.abs(i_cell) * dt_h
        d_ch = i_ch * dt_h

        tau1 = self.tau + dt_h
        d_cal = calendar_rate(temp_c, soc, ap) * (np.sqrt(tau1) - np.sqrt(self.tau))
        k_ht, k_lt, k_hs = cycle_rates(temp_c, soc, i_ch, ap)
        tot1, ch1 = self.phi_tot + d_tot, self.phi_ch + d_ch
        d_cyc = (
            k_ht * (np.sqrt(tot1) - np.sqrt(self.phi_tot))
            + k_lt * (np.sqrt(ch1) - np.sqrt(self.phi_ch))
            + k_hs * d_ch
        )
        self.tau, self.phi_tot, self.phi_ch = tau1, tot1, ch1
        d_cal, d_cyc = 100.0 * d_cal, 100.0 * d_cyc
        if active is not None:  # retired packs stop ageing in the evaluation
            d_cal, d_cyc = d_cal * active, d_cyc * active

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
