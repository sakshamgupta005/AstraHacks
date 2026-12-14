"""Just-in-time scheduler (ADR 006).

Same hand-out rule as the baseline (oldest full pack first). Charging differs: every
`forecast.refresh_min` it plans each station, open or closed, from the hourly P90
demand profile of the next `scheduler.lookahead_h` hours (zero while the station is closed;
demand that moves to open stations while neighbours are closed is in the forecast).

- Pack j beyond the full + charging ones is due when the cumulative P90 demand plus
  `scheduler.spare_packs` first reaches full + charging + j; due `jit_margin_min` early.
- Start times are filled backwards from those deadlines on the station's chargers, so a
  long chain of charges (a morning rush at a 24-hour station) starts early enough.
- Scarcity: if the P90 need by some slot exceeds the station's whole stock plus the
  returns it can recharge by then, or the packs that must be charged by then exceed
  `charger_saturation` of what its chargers can turn round, every pack is charged now
  (as the baseline would): stranding and partial swaps are never traded for wear.
- Packs whose start time has come are plugged in, highest SoC first. A pack due now always
  starts now: the spare buffer is a hard floor whenever a charger and a pack are free.
- At a closed station, sessions the plan did not start are paused.
- Until the forecast has one full day of swap history, it behaves like the baseline.

**Advisory mode** (`compliance` < 1): each returned pack follows the plan with
probability `compliance`; otherwise staff do what they do today (plug in at once, to
100 %), and such packs are not paused at closing.

Why: calendar ageing at 100 % SoC is 2.3-3.3x that at a 20-30 % returned SoC
(Schimpe et al. 2018, Eq. 9; docs/savings.md).
"""

from __future__ import annotations

import heapq
from datetime import datetime
from typing import TYPE_CHECKING

import numpy as np

from bg.common.config import Params
from bg.forecast.model import Z90, FleetForecaster, ForecastParams
from bg.sim import battery_physics as phys
from bg.sim.policies.base import ChargeCommand
from bg.sim.policies.baseline import BaselinePolicy

if TYPE_CHECKING:
    from bg.sim.world import World


def hours_to_full_table(params: Params, c_rate: float, target: float) -> np.ndarray:
    """Hours to charge from SoC g (0.1 % grid, 1001 points) to `target` at `c_rate`."""
    eff = float(params("charging.efficiency"))
    t_start = float(params("charging.taper_start_soc"))
    t_min = float(params("charging.taper_min_fraction"))
    grid = np.linspace(0.0, 100.0, 1001)
    rate = c_rate * 100.0 * eff * phys.taper_fraction(grid, t_start, t_min)  # %/h
    step_h = np.where(grid < target, (grid[1] - grid[0]) / rate, 0.0)
    return np.cumsum(step_h[::-1])[::-1]


def backward_fill(
    socs: list[float], n_chargers: int, ready_by: float, now: float, hours_from: np.ndarray
) -> list[float]:
    """Start times (epoch s) so each pack is full by `ready_by` on `n_chargers` chargers;
    the latest slots go first. Starts earlier than `now` are clamped to `now`."""
    free_by = [(-ready_by, c) for c in range(max(n_chargers, 1))]
    heapq.heapify(free_by)
    out = []
    for soc in socs:
        neg_t, c = heapq.heappop(free_by)
        dur = float(hours_from[int(np.clip(round(soc * 10), 0, 1000))]) * 3600.0
        start = max(-neg_t - dur, now)
        heapq.heappush(free_by, (-start, c))
        out.append(start)
    return out


def latest_starts(durs_s: list[float], deadlines: list[float], n_chargers: int) -> list[float]:
    """Latest start (epoch s) for each pack so it is full by its deadline, packs sharing
    `n_chargers` chargers. Filled backwards from the latest deadline (each charger takes the
    latest pack it still can)."""
    order = sorted(range(len(durs_s)), key=lambda j: -deadlines[j])
    free_until = [float("inf")] * max(n_chargers, 1)
    heap = [-t for t in free_until]  # max-heap of the time each charger is free until
    heapq.heapify(heap)
    out = [0.0] * len(durs_s)
    for j in order:
        free = -heapq.heappop(heap)
        start = min(deadlines[j], free) - durs_s[j]
        heapq.heappush(heap, -start)
        out[j] = start
    return out


class OvernightScheduler(BaselinePolicy):
    name = "scheduler"

    def __init__(self, params: Params, compliance: float | None = None):
        super().__init__(params)
        self.params = params
        self.margin_h = float(params("scheduler.jit_margin_min")) / 60.0
        self.horizon_h = float(params("scheduler.horizon_h"))
        self.lookahead = int(params("scheduler.lookahead_h"))
        self.typical_return_soc = float(params("drivers.swap_threshold_soc_mean"))
        self.saturation = float(params("scheduler.charger_saturation"))
        self.spare = int(params("scheduler.spare_packs"))
        self.noise = float(params("scheduler.forecast_noise_frac"))
        self.compliance = float(
            params("scheduler.compliance") if compliance is None else compliance
        )
        if self.compliance < 1.0:
            self.name = f"advisory{round(self.compliance * 100)}"
        self.refresh_s = float(params("forecast.refresh_min")) * 60.0
        self._hours_from = hours_to_full_table(params, self.c_rate, self.target)
        self.fc: FleetForecaster | None = None
        self._active = False  # False until the forecast has history: baseline behaviour
        self._next_refresh = -np.inf
        self._queue: dict[int, list[tuple[float, int]]] = {}  # station -> (start, pack)
        self._planned: set[int] = set()
        self._comply: dict[int, bool] = {}
        self._rng: np.random.Generator | None = None

    # ---------------------------------------------------------------- helpers

    def _setup(self, world: World) -> None:
        if self.fc is None:
            self.fc = FleetForecaster(
                world.stations.n,
                world.drivers.home,
                world.open_h,
                world.close_h,
                ForecastParams.from_params(self.params),
                world.nearest_24h,
            )
            self._rng = np.random.default_rng((world.seed, 9003))

    def hours_to_full(self, soc: float) -> float:
        return float(self._hours_from[int(np.clip(round(soc * 10), 0, 1000))])

    def complies(self, b: int) -> bool:
        if self.compliance >= 1.0:
            return True
        if b not in self._comply:
            self._comply[b] = bool(self._rng.random() < self.compliance)
        return self._comply[b]

    def _local_day(self, world: World, now: datetime) -> int:
        return int((now + world.tz).timestamp() // 86400)

    def on_swap(self, world, station, now, driver=None, soc_in=None, b_in=None) -> None:
        self._setup(world)
        if driver is not None:
            day = self._local_day(world, now)
            self.fc.on_swap(station, driver, soc_in, world.local_hour(now), day)
        if b_in is not None and self.compliance < 1.0:
            self._comply[b_in] = bool(self._rng.random() < self.compliance)  # a new return

    def _noisy(self, x: np.ndarray) -> np.ndarray:
        if self.noise <= 0:
            return x
        return x * (1.0 + self._rng.uniform(-self.noise, self.noise, x.shape))

    def _refresh(self, world: World, now: datetime) -> None:
        el = (now - world.start_ts).total_seconds()
        if el < self._next_refresh:
            return
        self._next_refresh = el + self.refresh_s
        self.fc.roll(self._local_day(world, now))
        vsoc = world.soc[world.driver_batt]
        self.fc.observe(el, vsoc)
        self._active = bool(self.fc.days)
        if not self._active:
            return
        prof = self._noisy(self.fc.hourly(world.local_hour(now), self.lookahead, vsoc))
        self._queue = {
            s: self._deadline_plan(world, now, s, prof[s]) for s in range(world.stations.n)
        }

    def _deadline_plan(self, world: World, now: datetime, s: int, prof: np.ndarray):
        """Start times for waiting packs at station s. Slot k (hour k from now) needs
        ceil(P90 of cumulative demand through slot k) + spare packs full by its start (minus
        the JIT margin). Full packs count from now; charging packs from their ETA; waiting
        packs fill the rest, filled backwards on the station's chargers."""
        fp = self.fc.fp
        cum = np.cumsum(prof)
        need = np.ceil(cum + Z90 * np.sqrt(fp.phi * cum + fp.phi0)) + self.spare
        inv = world.inventory
        t0 = now.timestamp() - self.margin_h * 3600.0
        slot_t = t0 + 3600.0 * np.arange(need.size)
        eta = np.array(
            [
                now.timestamp() + self.hours_to_full(float(world.soc[b])) * 3600.0
                for b in inv.charging[s]
            ]
        )
        supply = len(inv.ready[s]) + np.array([(eta <= t).sum() for t in slot_t])
        from_waiting = np.maximum.accumulate(np.maximum(need - supply, 0)).astype(int)
        waiting = sorted(
            (b for b in inv.waiting[s] if self.complies(b)), key=lambda b: -world.soc[b]
        )
        stock = len(inv.ready[s]) + len(inv.charging[s]) + len(inv.waiting[s])
        # Returns from swaps at least one charge time before slot k can be full again by k.
        lag = int(np.ceil(self.hours_to_full(self.typical_return_soc)))
        recharged = np.r_[np.zeros(lag), cum[:-lag]] if lag else cum
        short = np.nonzero(need - recharged >= stock)[0]
        # Charger-bound: packs that must be charged by slot k (from the shelf now or
        # returned later) vs what the chargers can turn round by then.
        t_c = max(self.hours_to_full(self.typical_return_soc), 1e-6)
        n_chg = int(world.stations.n_chargers[s])
        hours = np.maximum(np.arange(need.size) - self.margin_h, 0.0)
        bound = np.nonzero(
            np.maximum(need - supply, 0) >= self.saturation * n_chg * hours / t_c + 1
        )[0]
        if (short.size or bound.size) and waiting:
            # Scarcity (e.g. the morning rush at a 24-hour station while others are closed):
            # demand outruns everything the station holds plus what it can turn round.
            # Hard constraint: charge every pack now, as the baseline would. Just-in-time
            # timing is not attempted here; it stranded more drivers on thin history.
            return [(t0, b) for b in waiting]
        n = min(len(waiting), int(from_waiting[-1]))
        if n == 0:
            return []
        deadlines = [float(slot_t[np.searchsorted(from_waiting, j)]) for j in range(1, n + 1)]
        packs = waiting[:n]
        durs = [self.hours_to_full(float(world.soc[b])) * 3600.0 for b in packs]
        starts = latest_starts(durs, deadlines, int(world.stations.n_chargers[s]))
        return sorted(zip(starts, packs, strict=True))

    # ---------------------------------------------------------------- policy

    def pause_charging(self, world: World, now: datetime) -> list[int]:
        self._setup(world)
        inv = world.inventory
        out = []
        for s in np.nonzero(~world.open_mask(now))[0]:
            for b in inv.charging[s]:
                if b not in self._planned and self.complies(b):
                    out.append(b)
        return out

    def plan_charging(self, world: World, now: datetime) -> list[ChargeCommand]:
        self._setup(world)
        self._refresh(world, now)
        is_open = world.open_mask(now)
        inv = world.inventory
        t = now.timestamp()
        cmds: list[ChargeCommand] = []
        for s in range(world.stations.n):
            if not self._active:
                if is_open[s]:
                    cmds += self._plug(world, now, s, len(inv.free_chargers[s]))
                continue
            free = len(inv.free_chargers[s])
            if is_open[s]:  # staff plug in packs that ignore the advice at once
                ignored = [b for b in inv.waiting[s] if not self.complies(b)]
                got = self._plug(world, now, s, free, ignored) if ignored else []
                cmds += got
                free -= len(got)
            q = self._queue.get(s, [])
            while q and free > 0 and q[0][0] <= t:
                _, b = q.pop(0)
                if world.station[b] != s or b not in inv.waiting[s]:
                    continue
                cmds.append(ChargeCommand(b, self.c_rate, self.target))
                self._planned.add(b)
                free -= 1
        return cmds
