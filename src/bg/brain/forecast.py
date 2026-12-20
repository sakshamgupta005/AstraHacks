"""Station demand forecast with calibrated bands (rule B2, split-conformal).

Point forecast: per station and local hour, the mean of the packs handed out in that hour
on the last `days` days (seasonal naive; Guardian's own swap records). Band for quantile q
over the next H hours: point sum + the q-quantile of that station's recent H-hour residuals
(actual - point). With `calibrate=False` the band is the uncalibrated Poisson-style
point + z_q * sqrt(point), so coverage can be compared before and after.
"""

from __future__ import annotations

from collections import deque
from statistics import NormalDist

import numpy as np


class StationForecaster:
    def __init__(self, n_st: int, days: int = 7, keep_h: int = 14 * 24, pool_min: int = 48):
        self.n = n_st
        self.days = days
        self.hist: deque[np.ndarray] = deque(maxlen=days)  # finished local days, (n, 24)
        self.today = np.zeros((n_st, 24))
        self.resid: list[deque[float]] = [deque(maxlen=keep_h) for _ in range(n_st)]
        self.pool_min = pool_min
        self.last_hour: int | None = None  # absolute local hour (day * 24 + hour) open
        self.cover = {"raw": [0, 0], "cal": [0, 0]}  # hits, total (hourly, q = 0.9)

    @property
    def ready(self) -> bool:
        return len(self.hist) >= 2

    def point(self, hour: int, h: int = 1) -> np.ndarray:
        """Packs expected per station over hours hour .. hour+h-1 (local)."""
        if not self.hist:
            return np.zeros(self.n)
        m = np.mean(np.stack(self.hist), axis=0)  # (n, 24)
        idx = [(hour + k) % 24 for k in range(h)]
        return m[:, idx].sum(axis=1)

    def observe(self, s: int, day: int, hour: int, k: float = 1.0) -> None:
        self.roll(day, hour)
        self.today[s, hour] += k

    def roll(self, day: int, hour: int) -> list[int]:
        """Close every finished hour up to (day, hour): residuals, coverage, finished days.
        Returns stations whose last closed hour was a surprise (rule B8)."""
        now = day * 24 + hour
        if self.last_hour is None:
            self.last_hour = now
            return []
        surprise: list[int] = []
        while self.last_hour < now:
            h0 = self.last_hour % 24
            if self.ready:
                f = self.point(h0)
                a = self.today[:, h0]
                band_raw = f + NormalDist().inv_cdf(0.9) * np.sqrt(np.maximum(f, 0.25))
                band_cal = f + self.q_resid(0.9, 1)
                for k, band in (("raw", band_raw), ("cal", band_cal)):
                    self.cover[k][0] += int((a <= band).sum())
                    self.cover[k][1] += self.n
                for s in range(self.n):
                    self.resid[s].append(float(a[s] - f[s]))
                    if abs(a[s] - f[s]) > max(3.0, 2.0 * np.sqrt(max(f[s], 1.0))):
                        surprise.append(s)
            if h0 == 23:  # the local day is finished
                self.hist.append(self.today.copy())
                self.today[:] = 0.0
            self.last_hour += 1
        return surprise

    def q_resid(self, q, h: int) -> np.ndarray:
        """Per station: q-quantile (scalar or one per station) of recent h-hour residual sums;
        the pooled residuals are used where a station has fewer than pool_min."""
        qa = np.broadcast_to(np.asarray(q, dtype=float), (self.n,))
        per = []
        for s in range(self.n):
            r = np.array(self.resid[s])
            per.append(np.convolve(r, np.ones(h), "valid") if r.size >= h else np.zeros(0))
        pooled = np.concatenate(per) if per else np.zeros(0)
        out = np.zeros(self.n)
        for s, x in enumerate(per):
            src = x if x.size >= self.pool_min else pooled
            out[s] = float(np.quantile(src, qa[s])) if src.size else 0.0
        return out

    def band(self, hour: int, h: int, q, calibrate: bool) -> np.ndarray:
        f = self.point(hour, h)
        if calibrate:
            return np.maximum(f + self.q_resid(q, h), 0.0)
        qa = np.broadcast_to(np.asarray(q, dtype=float), (self.n,))
        z = np.array([NormalDist().inv_cdf(min(max(v, 0.5), 0.999)) for v in qa])
        return f + z * np.sqrt(np.maximum(f, 0.25))

    def rates_ahead(self, hour: int, n_h: int) -> np.ndarray:
        """(stations, n_h) point forecast per hour for the next n_h hours."""
        if not self.hist:
            return np.zeros((self.n, n_h))
        m = np.mean(np.stack(self.hist), axis=0)
        return m[:, [(hour + k) % 24 for k in range(n_h)]]

    def coverage(self) -> dict:
        return {k: (v[0] / v[1] if v[1] else None) for k, v in self.cover.items()}


def sample_demand_scenarios(
    fc: StationForecaster,
    station_ids,
    start: int,
    horizon_h: int,
    n: int,
    seed: int,
) -> np.ndarray:
    """N plausible demand paths per station, (len(station_ids), n, horizon_h), packs per hour.

    Read-only and drawn only from Guardian's own forecast `fc` (built from its swap records,
    never simulator truth): the P50 path (seasonal point forecast from local hour `start`)
    plus a block of the station's own recent hourly errors, so the error pattern within the
    block is kept. A station with fewer than `horizon_h` recorded errors draws them from a
    normal whose spread matches its P10-P90 band. Paths are clipped at 0 and rounded.
    """
    rng = np.random.default_rng(seed)
    p50 = fc.rates_ahead(int(start) % 24, horizon_h)
    p10 = fc.band(int(start) % 24, 1, 0.1, False)
    p90 = fc.band(int(start) % 24, 1, 0.9, False)
    out = np.zeros((len(station_ids), n, horizon_h))
    for i, s in enumerate(station_ids):
        r = np.array(fc.resid[s])
        if r.size >= horizon_h:
            k = rng.integers(0, r.size - horizon_h + 1, n)
            err = np.stack([r[j : j + horizon_h] for j in k])
        else:
            sd = max((p90[s] - p10[s]) / 2.563, 0.5)
            err = rng.normal(0.0, sd, (n, horizon_h))
        out[i] = np.maximum(np.round(p50[s][None, :] + err), 0.0)
    return out
