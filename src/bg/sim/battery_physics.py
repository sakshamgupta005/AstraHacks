"""Vectorised battery step functions. Pure: arrays in, arrays out.

Sign convention: current > 0 discharging, current < 0 charging.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bg.common.config import Params

FloatArr = np.ndarray


@dataclass(frozen=True)
class PackSpec:
    nominal_v: float
    nominal_kwh: float
    r_ohm: float
    c_th_j_per_k: float
    tau_s: float
    ocv_soc: np.ndarray
    ocv_pack_v: np.ndarray

    @property
    def capacity_ah(self) -> float:
        return self.nominal_kwh * 1000.0 / self.nominal_v

    @property
    def energy_wh(self) -> float:
        return self.nominal_kwh * 1000.0

    @classmethod
    def from_params(cls, p: Params) -> PackSpec:
        cells = p("battery.series_cells")
        return cls(
            nominal_v=float(p("battery.nominal_voltage_v")),
            nominal_kwh=float(p("battery.nominal_kwh")),
            r_ohm=float(p("battery.internal_resistance_ohm")),
            c_th_j_per_k=float(p("battery.thermal_mass_j_per_k")),
            tau_s=float(p("battery.thermal_tau_s")),
            ocv_soc=np.asarray(p("battery.ocv_soc_points"), dtype=float),
            ocv_pack_v=np.asarray(p("battery.ocv_cell_v"), dtype=float) * cells,
        )


def ocv(soc: FloatArr, spec: PackSpec) -> FloatArr:
    """Open-circuit pack voltage from a piecewise-linear LFP curve."""
    return np.interp(soc, spec.ocv_soc, spec.ocv_pack_v)


def terminal_voltage(soc: FloatArr, current_a: FloatArr, spec: PackSpec) -> FloatArr:
    """V = OCV - I*R (discharge lowers it, charge raises it)."""
    return ocv(soc, spec) - current_a * spec.r_ohm


def discharge(soc: FloatArr, energy_wh: FloatArr, spec: PackSpec) -> FloatArr:
    """Remove `energy_wh` from the pack; SoC is clipped to [0, 100]."""
    return np.clip(soc - energy_wh / spec.energy_wh * 100.0, 0.0, 100.0)


def relax_temperature(
    temp_c: FloatArr, env_c: FloatArr, heat_w: FloatArr, dt_s: float, spec: PackSpec
) -> FloatArr:
    """Lumped thermal model, exact solution (stable for any dt).

    dT/dt = heat/C_th - (T - T_env)/tau  =>  T_eq = T_env + heat*tau/C_th,
    T(t+dt) = T_eq + (T - T_eq) * exp(-dt/tau).
    """
    t_eq = env_c + heat_w * spec.tau_s / spec.c_th_j_per_k
    return t_eq + (temp_c - t_eq) * np.exp(-dt_s / spec.tau_s)


def joule_heat_w(current_a: FloatArr, spec: PackSpec) -> FloatArr:
    return current_a * current_a * spec.r_ohm


def taper_fraction(soc: FloatArr, taper_start: float, min_fraction: float) -> FloatArr:
    """Crude CC-CV: full current below `taper_start`, linear down to `min_fraction` at 100 %."""
    over = np.clip((soc - taper_start) / (100.0 - taper_start), 0.0, 1.0)
    return 1.0 - (1.0 - min_fraction) * over


def charge_step(
    soc: FloatArr,
    c_rate: FloatArr,
    target_soc: FloatArr,
    dt_s: float,
    spec: PackSpec,
    efficiency: float,
    taper_start: float,
    taper_min: float,
) -> tuple[FloatArr, FloatArr, FloatArr]:
    """Advance charging packs by dt.

    Returns (new_soc, current_a (<= 0), energy_kwh stored in the pack this step).
    A pack at/above its target draws no current.
    """
    active = soc < target_soc
    i_mag = c_rate * spec.capacity_ah * taper_fraction(soc, taper_start, taper_min)
    i_mag = np.where(active, i_mag, 0.0)
    d_soc = i_mag * dt_s / 3600.0 / spec.capacity_ah * 100.0 * efficiency
    new_soc = np.minimum(soc + d_soc, np.maximum(target_soc, soc))
    new_soc = np.clip(new_soc, 0.0, 100.0)
    energy_kwh = (new_soc - soc) / 100.0 * spec.nominal_kwh
    return new_soc, -i_mag, energy_kwh
