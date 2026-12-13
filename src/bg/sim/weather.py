"""Delhi ambient temperature: monthly mean max/min with a daily cosine curve.

T(h) = mean + amp * cos(2*pi*(h - peak_hour)/24), so the max is at `peak_hour` (IST)
and the min 12 h earlier. Monthly values are approx IMD normals (see params.yaml).
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from bg.common.config import Params


class Weather:
    def __init__(self, params: Params, tz_offset_hours: float):
        self.tmax = params("weather.monthly_max_c")
        self.tmin = params("weather.monthly_min_c")
        self.peak_hour = float(params("weather.peak_hour_local"))
        self.tz = timedelta(hours=tz_offset_hours)

    def ambient_c(self, ts: datetime) -> float:
        local = ts + self.tz
        m = local.month - 1
        hour = local.hour + local.minute / 60 + local.second / 3600
        mean = (self.tmax[m] + self.tmin[m]) / 2
        amp = (self.tmax[m] - self.tmin[m]) / 2
        return mean + amp * math.cos(2 * math.pi * (hour - self.peak_hour) / 24)
