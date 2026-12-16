"""Swap-demand forecast per station: P50 and P90 swaps in [now, now + horizon).

Two signals, both from data a real operator has:

- **Habit**: swaps per station per local hour over the last days (swap log), decayed with a
  half-life. Expected count over the window, cut at the station's closing time.
- **Live**: every vehicle currently driving (its pack's SoC is falling) with its observed
  drain rate (%/h, from telemetry) and its usual swap SoC (learned from its own swap log).
  Time to swap = (SoC - swap SoC) / drain; P(swap in window) is a normal CDF around that
  time. Summed per station (the station it swaps at most often, else its home station).

The live signal only sees vehicles already driving, so it is used for the first
`live_horizon_h` hours; after that the habit alone:
P50 = b_live * live(first hour) + b_habit * habit(first hour) + habit(rest of window),
weights fitted on the dev seed (scripts/forecast_eval.py --fit).
P90 = P50 + z90 * sqrt(phi * P50 + phi0) (over-dispersed Poisson; phi fitted on the dev
seed so ~90 % of windows fall at or below it).

Optional `driver_intent` (Day 4): drivers telling the app "I'll swap at station X at time
t". An intent inside the window counts as a near-certain swap there and replaces that
driver's live contribution.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import erf, sqrt

import numpy as np

from bg.common.config import Params

Z90 = 1.2816


@dataclass(frozen=True)
class DriverIntent:
    station: int  # station index
    expected_h: float  # hours from now
    driver: int | None = None  # driver index, if known (de-duplicates the live signal)
    weight: float | None = None  # swaps per intent (driver reliability); None: intent_prob


@dataclass(frozen=True)
class ForecastParams:
    habit_half_life_days: float
    habit_days: int
    b_live: float
    b_habit: float
    phi: float
    phi0: float
    timing_cv: float
    timing_floor_h: float
    intent_prob: float
    live_horizon_h: float = 1.0
    z90_short: float = Z90  # P90 multiplier for windows <= live_horizon_h (conformal fit)

    @classmethod
    def from_params(cls, p: Params) -> ForecastParams:
        f = "forecast."
        return cls(
            habit_half_life_days=p(f + "habit_half_life_days"),
            habit_days=int(p(f + "habit_days")),
            b_live=p(f + "b_live"),
            b_habit=p(f + "b_habit"),
            phi=p(f + "dispersion_phi"),
            phi0=p(f + "dispersion_phi0"),
            timing_cv=p(f + "timing_cv"),
            timing_floor_h=p(f + "timing_floor_h"),
            intent_prob=p(f + "intent_prob"),
            live_horizon_h=p(f + "live_horizon_h"),
            z90_short=p(f + "z90_short"),
        )


_erf = np.vectorize(erf)


def _norm_cdf(x: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + _erf(np.asarray(x) / sqrt(2.0)))


def window_weights(h_from: float, horizon_h: float, close_h: float, open_h: float) -> np.ndarray:
    """Hours of each local hour-of-day (0..23) inside [h_from, h_from + horizon), skipping
    hours when the station is closed (open_h <= h < close_h; 24-hour: 0, 24)."""
    w = np.zeros(24)
    t, end = h_from, h_from + horizon_h
    while t < end - 1e-9:
        hr = int(np.floor(t)) % 24
        step = min(np.floor(t) + 1.0, end) - t
        hod = t % 24.0
        if open_h <= hod < close_h:
            w[hr] += step
        t += step
    return w


def habit_rate(counts: np.ndarray, fp: ForecastParams) -> np.ndarray:
    """counts: (n_stations, n_days, 24), oldest day first. Returns swaps/hour (n, 24)."""
    n_days = counts.shape[1]
    if n_days == 0:
        return np.zeros((counts.shape[0], 24))
    age = np.arange(n_days)[::-1]  # 0 = most recent day
    wts = 0.5 ** (age / fp.habit_half_life_days)
    return np.tensordot(counts, wts / wts.sum(), axes=([1], [0]))


def habit_expected(
    rate: np.ndarray, h_from: float, horizon_h: float, open_h, close_h
) -> np.ndarray:
    out = np.zeros(rate.shape[0])
    for s in range(rate.shape[0]):
        out[s] = rate[s] @ window_weights(h_from, horizon_h, float(close_h[s]), float(open_h[s]))
    return out


def live_expected(
    soc: np.ndarray,
    drain_pct_h: np.ndarray,
    swap_soc: np.ndarray,
    station: np.ndarray,
    active: np.ndarray,
    horizon_h: float,
    n_stations: int,
    fp: ForecastParams,
    h_from_local: float | None = None,
    open_h: np.ndarray | None = None,
    close_h: np.ndarray | None = None,
    nearest_24h: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Expected swaps per station from vehicles driving now. Returns (per station, per
    driver probability). With hours given, a driver whose station will be closed when the
    pack runs down is sent to the nearest 24-hour station (dropped if there is none)."""
    rate = np.maximum(drain_pct_h, 1e-6)
    t_hit = np.maximum(soc - swap_soc, 0.0) / rate
    sigma = fp.timing_cv * t_hit + fp.timing_floor_h
    p = np.where(active, _norm_cdf((horizon_h - t_hit) / sigma), 0.0)
    dest = np.asarray(station, dtype=np.int64)
    if h_from_local is not None and open_h is not None:
        hod = (h_from_local + np.minimum(t_hit, horizon_h)) % 24.0
        is_open = (open_h[dest] <= hod) & (hod < close_h[dest])
        alt = nearest_24h[dest] if nearest_24h is not None else np.full(dest.size, -1)
        p = np.where(is_open | (alt >= 0), p, 0.0)
        dest = np.where(is_open, dest, np.maximum(alt, 0))
    return np.bincount(dest, weights=p, minlength=n_stations), p


def combine(
    live: np.ndarray,
    habit_near: np.ndarray,
    habit_rest: np.ndarray,
    fp: ForecastParams,
    horizon_h: float | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    p50 = np.maximum(fp.b_live * live + fp.b_habit * habit_near + habit_rest, 0.0)
    short = horizon_h is not None and horizon_h <= fp.live_horizon_h
    p90 = p50 + (fp.z90_short if short else Z90) * np.sqrt(fp.phi * p50 + fp.phi0)
    return p50, p90


def apply_intents(
    live_by_station: np.ndarray,
    live_by_driver: np.ndarray,
    driver_station: np.ndarray,
    intents: list[DriverIntent] | None,
    horizon_h: float,
    fp: ForecastParams,
) -> tuple[np.ndarray, np.ndarray]:
    """Returns (live without the drivers who declared an intent, intent swaps per station).
    Intent swaps are added to P50 and P90 directly, not scaled like the live signal."""
    live = live_by_station.copy()
    add = np.zeros_like(live)
    for it in intents or []:
        if not (0.0 <= it.expected_h < horizon_h):
            continue
        if it.driver is not None and 0 <= it.driver < live_by_driver.size:
            live[driver_station[it.driver]] -= live_by_driver[it.driver]
        add[it.station] += fp.intent_prob if it.weight is None else it.weight
    return np.maximum(live, 0.0), add


class FleetForecaster:
    """Stateful forecaster fed with what an operator observes: the swap log and the live
    SoC of every vehicle's pack. Used by the simulator's scheduler and the evaluation."""

    def __init__(
        self, n_stations, home_station, open_h, close_h, fp: ForecastParams, nearest_24h=None
    ):
        self.fp = fp
        self.n_s = n_stations
        self.home = np.asarray(home_station, dtype=np.int64)
        n_d = self.home.size
        self.open_h, self.close_h = np.asarray(open_h, float), np.asarray(close_h, float)
        self.nearest_24h = None if nearest_24h is None else np.asarray(nearest_24h, np.int64)
        self.days: list[np.ndarray] = []  # completed days, oldest first: (n_s, 24)
        self.today = np.zeros((n_stations, 24))
        self.day: int | None = None
        self.swap_soc = np.full(n_d, np.nan)
        self.fleet_swap_soc = 20.0  # until the first swaps are seen
        self._n_swaps = 0
        self.st_counts: list[dict[int, int]] = [{} for _ in range(n_d)]
        self.station = self.home.copy()
        self.drain = np.full(n_d, np.nan)
        self.drain_norm = np.full(n_d, np.nan)  # his normal drain, slow average over days
        self.active = np.zeros(n_d, dtype=bool)
        self._last_soc: np.ndarray | None = None
        self._last_t = 0.0

    # ---------------------------------------------------------------- observations

    def roll(self, day: int) -> None:
        if self.day is None:
            self.day = day
        while self.day < day:
            self.days.append(self.today)
            self.days = self.days[-self.fp.habit_days :]
            self.today = np.zeros_like(self.today)
            self.day += 1

    def on_swap(self, station: int, driver: int, soc_in: float, local_hour: float, day: int):
        self.roll(day)
        self.today[station, int(local_hour) % 24] += 1
        sw = self.swap_soc[driver]
        self.swap_soc[driver] = soc_in if np.isnan(sw) else 0.7 * sw + 0.3 * soc_in
        self._n_swaps += 1
        self.fleet_swap_soc += (soc_in - self.fleet_swap_soc) / min(self._n_swaps, 1000)
        c = self.st_counts[driver]
        c[station] = c.get(station, 0) + 1
        if c[station] >= c.get(int(self.station[driver]), 0):
            self.station[driver] = station
        if self._last_soc is not None:
            self._last_soc[driver] = np.nan  # a swap breaks the drain measurement

    def observe(self, elapsed_s: float, vehicle_soc: np.ndarray) -> None:
        """Vehicle-pack SoC now; call every few minutes."""
        soc = np.asarray(vehicle_soc, dtype=float)
        if self._last_soc is not None and elapsed_s > self._last_t:
            dt_h = (elapsed_s - self._last_t) / 3600.0
            drop = self._last_soc - soc
            moving = np.nan_to_num(drop, nan=0.0) > 0.2
            r = drop / dt_h
            self.drain = np.where(
                moving, np.where(np.isnan(self.drain), r, 0.7 * self.drain + 0.3 * r), self.drain
            )
            a = min(dt_h / 30.0, 1.0)  # ~3 working days (30 driving hours) of memory
            self.drain_norm = np.where(
                moving,
                np.where(np.isnan(self.drain_norm), r, (1 - a) * self.drain_norm + a * r),
                self.drain_norm,
            )
            self.active = moving
        self._last_soc, self._last_t = soc.copy(), elapsed_s

    def arrivals(self, vehicle_soc: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Hours until each driving vehicle reaches its usual swap charge: at his normal
        drain (habit) and at today's drain (live). NaN when unknown or not driving."""
        sw = np.where(np.isnan(self.swap_soc), self.fleet_swap_soc, self.swap_soc)
        left = np.maximum(np.asarray(vehicle_soc, float) - sw, 0.0)
        ok = self.active & np.isfinite(self.drain) & np.isfinite(self.drain_norm)
        habit = np.where(ok, left / np.maximum(self.drain_norm, 1e-6), np.nan)
        live = np.where(ok, left / np.maximum(self.drain, 1e-6), np.nan)
        return habit, live, np.where(ok, self.drain / np.maximum(self.drain_norm, 1e-6), np.nan)

    # ---------------------------------------------------------------- prediction

    def hourly(self, h_from_local: float, n_slots: int, vehicle_soc=None, intents=None):
        """Expected swaps (P50) per station per one-hour slot, (n_s, n_slots). The first
        slot uses habit + live (and intents), the rest the habit. Demand that moves to open
        stations while others are closed is in the habit (learned where swaps happened)
        and in the live signal (routed to the nearest 24-hour station)."""
        counts = np.stack(self.days, axis=1) if self.days else np.zeros((self.n_s, 0, 24))
        prof = hourly_profile(
            habit_rate(counts, self.fp), h_from_local, n_slots, self.open_h, self.close_h
        )
        if vehicle_soc is not None:
            prof[:, 0] = self.predict(h_from_local, 1.0, vehicle_soc, intents)["p50"]
        return prof

    def predict(
        self,
        h_from_local: float,
        horizon_h: float,
        vehicle_soc: np.ndarray | None,
        intents: list[DriverIntent] | None = None,
        live: bool = True,
    ) -> dict[str, np.ndarray]:
        fp = self.fp
        counts = np.stack(self.days, axis=1) if self.days else np.zeros((self.n_s, 0, 24))
        rate = habit_rate(counts, fp)
        near_h = min(horizon_h, fp.live_horizon_h)
        habit = habit_expected(rate, h_from_local, horizon_h, self.open_h, self.close_h)
        habit_near = habit_expected(rate, h_from_local, near_h, self.open_h, self.close_h)
        naive = (
            habit_expected(counts[:, -1, :], h_from_local, horizon_h, self.open_h, self.close_h)
            if self.days
            else np.zeros(self.n_s)
        )
        lv = np.zeros(self.n_s)
        if live and vehicle_soc is not None:
            drain = np.where(
                np.isnan(self.drain),
                np.nanmedian(self.drain) if np.isfinite(self.drain).any() else 10.0,
                self.drain,
            )
            sw = np.where(np.isnan(self.swap_soc), self.fleet_swap_soc, self.swap_soc)
            lv, per_drv = live_expected(
                np.asarray(vehicle_soc, float),
                drain,
                sw,
                self.station,
                self.active,
                near_h,
                self.n_s,
                fp,
                h_from_local,
                self.open_h,
                self.close_h,
                self.nearest_24h,
            )
        else:
            per_drv = np.zeros(self.home.size)
        lv, add = apply_intents(lv, per_drv, self.station, intents, horizon_h, fp)
        rest = habit - habit_near
        if not (live and vehicle_soc is not None):
            habit_near = habit_near / max(fp.b_habit, 1e-9)  # habit only: weight 1
        p50, p90 = combine(lv, habit_near, rest, fp, horizon_h)
        return {"p50": p50 + add, "p90": p90 + add, "live": lv, "habit": habit, "naive": naive}


def hourly_profile(
    rate: np.ndarray, h_from_local: float, n_slots: int, open_h, close_h
) -> np.ndarray:
    """Expected swaps per station in each of the next `n_slots` one-hour slots from the
    habit rate (n_s, 24); zero while a station is closed (hours are whole hours)."""
    base = int(np.floor(h_from_local))
    f = h_from_local - base
    hods = (base + np.arange(n_slots + 1)) % 24
    o = np.asarray(open_h)[:, None]
    c = np.asarray(close_h)[:, None]
    r = rate[:, hods] * ((o <= hods[None, :]) & (hods[None, :] < c))
    return (1.0 - f) * r[:, :n_slots] + f * r[:, 1:]
