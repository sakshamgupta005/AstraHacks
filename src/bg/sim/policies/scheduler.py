"""Overnight just-in-time scheduler.

Same hand-out rule as the baseline. Charging differs:

- Just-in-time while open: a pack is plugged in only while the station's full + charging
  packs are fewer than the swaps it saw in the next `scheduler.horizon_h` hours (cut at
  closing) yesterday, times (1 + `buffer_frac`), and at least `min_ready_packs`. Other
  packs wait at their returned SoC. In the evening the horizon shrinks to closing, so
  packs are not charged just to sit full all night. (No history yet: baseline.)
- At closing, packs still on a charger are taken off; every pack waits at the SoC it has
  (returned packs stay at their returned SoC).
- Overnight, only as many packs as the first `horizon_h` after opening need (same rule)
  are charged; each station's chargers are planned backwards from opening, so they reach full
  `scheduler.jit_margin_min` before opening, not at closing time. Packs that cannot make
  it start at once; if no charger is free they retry every 10 minutes.

Why: calendar ageing at 100 % SoC is ~2.3-3.3x that at a 20-30 % returned SoC
(Schimpe et al. 2018, Eq. 9; docs/savings.md), and the shelf is where most wear happens.
Packs that became full before closing stay full.
"""

from __future__ import annotations

import heapq
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np

from bg.common.config import Params
from bg.sim import battery_physics as phys
from bg.sim.policies.base import ChargeCommand
from bg.sim.policies.baseline import BaselinePolicy

if TYPE_CHECKING:
    from bg.sim.world import World


class OvernightScheduler(BaselinePolicy):
    name = "scheduler"

    def __init__(self, params: Params):
        super().__init__(params)
        self.margin_h = float(params("scheduler.jit_margin_min")) / 60.0
        # Hours to charge from SoC g (0.1 % grid) to the target, at this policy's C-rate.
        eff = float(params("charging.efficiency"))
        t_start = float(params("charging.taper_start_soc"))
        t_min = float(params("charging.taper_min_fraction"))
        grid = np.linspace(0.0, 100.0, 1001)
        rate = self.c_rate * 100.0 * eff * phys.taper_fraction(grid, t_start, t_min)  # %/h
        step_h = np.where(grid < self.target, (grid[1] - grid[0]) / rate, 0.0)
        self._hours_from = np.cumsum(step_h[::-1])[::-1]  # time from grid[i] to target
        self._night: datetime | None = None  # opening time the current plan aims at
        self._queue: list[tuple[datetime, int]] = []  # (start time, battery)
        self._planned: set[int] = set()
        self.horizon_h = float(params("scheduler.horizon_h"))
        self.buffer = float(params("scheduler.buffer_frac"))
        self.min_ready = int(params("scheduler.min_ready_packs"))
        self._today: np.ndarray | None = None  # swaps per (station, local hour) today
        self._yesterday: np.ndarray | None = None
        self._day: int | None = None

    def _roll_day(self, world: World, now: datetime) -> None:
        day = int((now + world.tz).timestamp() // 86400)
        if self._today is None:
            self._today = np.zeros((world.stations.n, 24))
            self._day = day
        elif day != self._day:
            self._yesterday, self._today, self._day = self._today, np.zeros_like(self._today), day

    def on_swap(self, world: World, station: int, now: datetime) -> None:
        self._roll_day(world, now)
        self._today[station, int(world.local_hour(now)) % 24] += 1

    def _need(self, world: World, h_from: float) -> np.ndarray:
        """Packs to have full or charging per station: yesterday's swaps from local hour
        h_from to min(h_from + horizon, closing), times (1 + buffer), at least min_ready."""
        h_to = min(h_from + self.horizon_h, world.close_h)
        w = np.zeros(24)
        for hr in range(int(h_from), int(np.ceil(h_to))):
            w[hr] = min(hr + 1.0, h_to) - max(float(hr), h_from)
        return np.maximum(np.ceil(self._yesterday @ w * (1.0 + self.buffer)), self.min_ready)

    def hours_to_full(self, soc: float) -> float:
        return float(self._hours_from[int(np.clip(round(soc * 10), 0, 1000))])

    def pause_charging(self, world: World, now: datetime) -> list[int]:
        if world.is_open(now):
            self._night = None
            self._planned.clear()
            return []
        inv = world.inventory
        return [
            b for s in range(world.stations.n) for b in inv.charging[s] if b not in self._planned
        ]

    def plan_charging(self, world: World, now: datetime) -> list[ChargeCommand]:
        self._roll_day(world, now)
        if world.is_open(now):
            if self._yesterday is None:
                return super().plan_charging(world, now)
            need = self._need(world, world.local_hour(now))
            inv = world.inventory
            cmds: list[ChargeCommand] = []
            for st in range(world.stations.n):
                have = len(inv.ready[st]) + len(inv.charging[st])
                cmds += self._plug(world, now, st, int(need[st]) - have)
            return cmds
        opening = now + timedelta(hours=(world.open_h - world.local_hour(now)) % 24.0)
        if self._night is None or abs((opening - self._night).total_seconds()) > 3600:
            self._plan_night(world, now, opening)
        cmds: list[ChargeCommand] = []
        free = {}
        retry = []
        while self._queue and self._queue[0][0] <= now:
            _, b = heapq.heappop(self._queue)
            s = int(world.station[b])
            if s < 0 or b not in world.inventory.waiting[s]:
                continue
            free.setdefault(s, len(world.inventory.free_chargers[s]))
            if free[s] == 0:
                retry.append((now + timedelta(minutes=10), b))
                continue
            free[s] -= 1
            cmds.append(ChargeCommand(b, self.c_rate, self.target))
            self._planned.add(b)
        for item in retry:
            heapq.heappush(self._queue, item)
        return cmds

    def _plan_night(self, world: World, now: datetime, opening: datetime) -> None:
        self._night = opening
        self._queue = []
        ready_by = opening - timedelta(hours=self.margin_h)
        inv = world.inventory
        need = None if self._yesterday is None else self._need(world, world.open_h)
        for s in range(world.stations.n):
            packs = sorted(inv.waiting[s], key=lambda b: -world.soc[b])  # shortest first
            if need is not None:
                packs = packs[: max(0, int(need[s]) - len(inv.ready[s]))]
            if not packs:
                continue
            n_chg = len(inv.free_chargers[s]) + len(inv.charging[s])
            # Backward fill: each charger's "must be free by" time, latest first.
            free_by = [(-ready_by.timestamp(), c) for c in range(n_chg)]
            heapq.heapify(free_by)
            for b in packs:
                neg_t, c = heapq.heappop(free_by)
                start = datetime.fromtimestamp(-neg_t, tz=now.tzinfo) - timedelta(
                    hours=self.hours_to_full(float(world.soc[b]))
                )
                start = max(start, now)
                heapq.heappush(free_by, (-start.timestamp(), c))
                heapq.heappush(self._queue, (start, int(b)))
