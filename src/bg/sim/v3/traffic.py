"""Rush-hour traffic for World v3 (TomTom Traffic Index, New Delhi, hour x weekday).

`data/external/traffic/delhi_hourly_travel_time.csv`: travel time for 10 km every 2 hours
by weekday, and speed_factor = fastest slot / this slot (1.0 at night, ~0.46 at the
weekday 6 pm peak). Road travel time is multiplied by 1 / speed_factor, linearly
interpolated between slots.

Calibration: v2's speeds are already day averages, so v3 uses speed_factor divided by its
mean over 06:00-22:00 across the week (ASSUMPTION: drivers' working hours). Daytime km per
day stays as calibrated; rush hours are slower and nights faster.

The table is a public time-of-day pattern: Guardian may read it (never a given trip's
travel time, which stays inside the world).
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class Traffic:
    def __init__(self, path: Path, day_h: tuple[float, float] = (6.0, 22.0)):
        grid = np.full((7, 12), np.nan)  # weekday x 2-hour slot
        with path.open(encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(line for line in fh if not line.startswith("#"))]
        for r in rows:
            h = int(r["hour"].split(":")[0])
            grid[DAYS.index(r["day"].strip().lower()), h // 2] = float(r["speed_factor"])
        if np.isnan(grid).any():
            raise ValueError(f"{path.name}: missing weekday x 2-hour slots")
        self.grid = grid
        hrs = np.arange(day_h[0], day_h[1], 0.25)
        self.mean_day = float(
            np.mean([self.raw(d, h) for d in range(7) for h in hrs])
        )  # normaliser
        self.source = "TomTom Traffic Index, New Delhi (accessed 2026-12-20)"

    def raw(self, weekday: int, hour: float) -> float:
        """TomTom speed_factor at a local weekday (0 = Monday) and hour, interpolated
        linearly between 2-hour slots (wrapping across midnight to the next day)."""
        x = (hour % 24.0) / 2.0
        i = int(np.floor(x)) % 12
        f = x - np.floor(x)
        a = self.grid[weekday % 7, i]
        b = self.grid[(weekday + (i == 11)) % 7, (i + 1) % 12]
        return float(a + f * (b - a))

    def factor(self, local: datetime) -> float:
        """Speed multiplier vs the calibrated day-average speed (1.0 = average daytime)."""
        h = local.hour + local.minute / 60.0
        return self.raw(local.weekday(), h) / self.mean_day

    def factor_utc(self, now: datetime, tz: timedelta) -> float:
        return self.factor(now + tz)
