"""Driver generation and vectorised shift/driving helpers.

Each driver has one shift window per day (IST). Rush hours emerge from where the shift
start times cluster, not from a hardcoded demand curve.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bg.common.config import Params
from bg.common.schemas import Segment

SEGMENTS: tuple[Segment, ...] = (Segment.E_RICKSHAW, Segment.DELIVERY_2W)


@dataclass
class DriversStatic:
    segment: np.ndarray  # int8 index into SEGMENTS
    home: np.ndarray  # station index
    shift_start_h: np.ndarray
    shift_len_h: np.ndarray
    daily_km: np.ndarray
    threshold_soc: np.ndarray
    load_factor: np.ndarray
    wh_per_km: np.ndarray  # segment Wh/km x load factor

    @property
    def n(self) -> int:
        return self.segment.shape[0]

    @property
    def avg_speed_kmh(self) -> np.ndarray:
        return self.daily_km / self.shift_len_h


def build_drivers(
    n: int, station_weight: np.ndarray, rng: np.random.Generator, p: Params
) -> DriversStatic:
    shares = np.array([p(f"segments.{s.value}.share") for s in SEGMENTS], dtype=float)
    seg = rng.choice(len(SEGMENTS), size=n, p=shares / shares.sum()).astype(np.int8)

    def per_seg(key: str) -> np.ndarray:
        return np.array([p(f"segments.{s.value}.{key}") for s in SEGMENTS], dtype=float)[seg]

    home = rng.choice(len(station_weight), size=n, p=station_weight / station_weight.sum())
    start = rng.normal(per_seg("shift_start_hour_mean"), per_seg("shift_start_hour_sd")) % 24.0
    km = np.maximum(rng.normal(per_seg("daily_km_mean"), per_seg("daily_km_sd")), 10.0)
    thr = np.clip(
        rng.normal(p("drivers.swap_threshold_soc_mean"), p("drivers.swap_threshold_soc_sd"), n),
        p("drivers.swap_threshold_soc_min"),
        p("drivers.swap_threshold_soc_max"),
    )
    load = np.clip(
        rng.normal(p("drivers.load_factor_mean"), p("drivers.load_factor_sd"), n),
        p("drivers.load_factor_min"),
        p("drivers.load_factor_max"),
    )
    return DriversStatic(
        segment=seg,
        home=home.astype(np.int32),
        shift_start_h=start,
        shift_len_h=per_seg("shift_length_h"),
        daily_km=km,
        threshold_soc=thr,
        load_factor=load,
        wh_per_km=per_seg("wh_per_km") * load,
    )


def on_shift(local_hour: float, start_h: np.ndarray, len_h: np.ndarray) -> np.ndarray:
    """True where the local hour falls inside the (possibly overnight) shift window."""
    return ((local_hour - start_h) % 24.0) < len_h
