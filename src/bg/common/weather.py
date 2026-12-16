"""Delhi ambient temperature: the "weather feed" shared by the simulator and the ledger.

Weather is public, observable data (in production: an IMD / weather-API feed), not hidden
simulator state, so the ledger may read it.

T(t) = climatology(t) + anomaly(day)
  climatology: monthly mean max/min with a daily cosine, max at `peak_hour` (IST),
               min 12 h earlier (approx IMD normals, see params.yaml).
  anomaly:     day-to-day deviation (heat spells / cooler days): a 3-day moving sum of
               seeded Gaussian noise, so neighbouring days are correlated. Deterministic
               per calendar date (`weather.anomaly_seed`), so every caller sees the same
               weather history regardless of the simulator seed.
"""

from __future__ import annotations

import math
from pathlib import Path
from datetime import datetime, timedelta

import numpy as np

from bg.common.config import Params

_EPOCH_DAY0 = 719163  # date(1970, 1, 1).toordinal()
_SMOOTH = (0.5, 0.7, 0.5)  # weights over (day-2, day-1, day); unit variance after scaling


class Weather:
    def __init__(self, params: Params, tz_offset_hours: float, anomalies: bool = True):
        self.tmax = np.asarray(params("weather.monthly_max_c"), dtype=float)
        self.tmin = np.asarray(params("weather.monthly_min_c"), dtype=float)
        self.peak_hour = float(params("weather.peak_hour_local"))
        self.tz = timedelta(hours=tz_offset_hours)
        self.tz_s = tz_offset_hours * 3600.0
        self.anom_sd = float(params("weather.daily_anomaly_sd_c")) if anomalies else 0.0
        self.anom_seed = int(params("weather.anomaly_seed"))
        self._anom_cache: dict[int, float] = {}

    def _noise(self, ordinal: int) -> float:
        return float(np.random.default_rng((self.anom_seed, ordinal)).standard_normal())

    def anomaly_c(self, ordinal: int) -> float:
        """Anomaly for a local calendar day (proleptic Gregorian ordinal)."""
        if self.anom_sd == 0.0:
            return 0.0
        a = self._anom_cache.get(ordinal)
        if a is None:
            norm = math.sqrt(sum(w * w for w in _SMOOTH))
            z = sum(w * self._noise(ordinal - 2 + i) for i, w in enumerate(_SMOOTH))
            a = self.anom_sd * z / norm
            self._anom_cache[ordinal] = a
        return a

    def ambient_c(self, ts: datetime) -> float:
        local = ts + self.tz
        m = local.month - 1
        hour = local.hour + local.minute / 60 + local.second / 3600
        mean = (self.tmax[m] + self.tmin[m]) / 2
        amp = (self.tmax[m] - self.tmin[m]) / 2
        clim = mean + amp * math.cos(2 * math.pi * (hour - self.peak_hour) / 24)
        return float(clim + self.anomaly_c(local.toordinal()))

    def ambient_at(self, epoch_s: np.ndarray) -> np.ndarray:
        """Vectorised ambient for UTC epoch seconds (same result as `ambient_c`)."""
        local_s = np.asarray(epoch_s, dtype=float) + self.tz_s
        days = np.floor(local_s / 86400.0).astype(np.int64)
        hour = (local_s - days * 86400.0) / 3600.0
        months = days.astype("datetime64[D]").astype("datetime64[M]").astype(np.int64) % 12
        mean = (self.tmax[months] + self.tmin[months]) / 2
        amp = (self.tmax[months] - self.tmin[months]) / 2
        clim = mean + amp * np.cos(2 * np.pi * (hour - self.peak_hour) / 24)
        uniq, inv = np.unique(days, return_inverse=True)
        anom = np.array([self.anomaly_c(int(d) + _EPOCH_DAY0) for d in uniq])
        return clim + anom[inv]


class HourlyWeather:
    """Hourly temperatures from a bundled CSV (Simulation v2 cities; Open-Meteo archive).

    Rows are local time. The CSV covers one stand-in year: any date is mapped to the same
    month-day and hour in that year (2026 values stand in for 2027), linear in between.
    Same interface as `Weather`.
    """

    def __init__(self, csv_path, tz_offset_hours: float):
        rows = [
            ln.split(",")
            for ln in Path(csv_path).read_text(encoding="utf-8").splitlines()
            if ln and not ln.startswith("#") and not ln.startswith("time_local")
        ]
        t = np.array([np.datetime64(r[0]) for r in rows]).astype("datetime64[m]")
        self.year = int(str(t[0])[:4])
        self.t0 = t[0].astype(np.int64)  # minutes since epoch (local)
        self.temp = np.array([float(r[1]) for r in rows])
        self.tz_s = tz_offset_hours * 3600.0
        self.tz = timedelta(hours=tz_offset_hours)

    def _local_minutes(self, epoch_s: np.ndarray) -> np.ndarray:
        local = (np.asarray(epoch_s, dtype=float) + self.tz_s).astype("datetime64[s]")
        md = local - local.astype("datetime64[Y]")
        base = np.datetime64(f"{self.year}-01-01", "s")
        shifted = base + md
        return (shifted.astype("datetime64[s]").astype(np.int64) / 60.0) - self.t0

    def ambient_at(self, epoch_s: np.ndarray) -> np.ndarray:
        m = self._local_minutes(epoch_s) / 60.0  # hours since the first row
        i = np.clip(np.floor(m).astype(np.int64), 0, self.temp.size - 2)
        f = np.clip(m - i, 0.0, 1.0)
        return self.temp[i] * (1 - f) + self.temp[i + 1] * f

    def ambient_c(self, ts: datetime) -> float:
        return float(self.ambient_at(np.array([ts.timestamp()]))[0])
