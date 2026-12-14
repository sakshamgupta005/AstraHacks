"""Just-in-time scheduler (ADR 006).

Same hand-out rule as the baseline (oldest full pack first). Charging differs:

- **While a station is open**, it keeps full + charging packs at the P90 forecast of swaps
  in the next `scheduler.horizon_h` hours (cut at its closing time) plus
  `scheduler.spare_packs`. Other returned packs wait at their returned SoC.
- **At closing**, packs still charging are taken off their chargers.
- **Overnight**, only the packs the first `horizon_h` after opening need are charged,
  planned backwards from opening so they reach full `jit_margin_min` before it. A pack
  that cannot make it starts at once; with no free charger it retries every 10 minutes.
- Until the forecast has one full day of swap history, it behaves like the baseline.

The forecast (`bg.forecast.model.FleetForecaster`) sees only what an operator sees: the
swap log and the live SoC of every vehicle's pack.

**Advisory mode** (`compliance` < 1): the plan is advice. Each returned pack's handling
follows it with probability `compliance`; otherwise staff do what they do today (plug it
in at once, to 100 %). Packs on the "ignored" side are also not paused at closing.

Why: calendar ageing at 100 % SoC is 2.3-3.3x that at a 20-30 % returned SoC
(Schimpe et al. 2018, Eq. 9; docs/savings.md).
"""

from __future__ import annotations

import heapq
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np

from bg.common.config import Params
from bg.forecast.model import FleetForecaster, ForecastParams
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


class OvernightScheduler(BaselinePolicy):
    name = "scheduler"

    def __init__(self, params: Params, compliance: float | None = None):
        super().__init__(params)
        self.params = params
        self.margin_h = float(params("scheduler.jit_margin_min")) / 60.0
        self.horizon_h = float(params("scheduler.horizon_h"))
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
        self._need: np.ndarray | None = None
        self._next_refresh = -np.inf
        self._night: dict[int, datetime] = {}  # station -> opening its plan aims at
        self._queue: list[tuple[datetime, int]] = []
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
        if not self.fc.days:
            self._need = None  # no history yet: baseline behaviour
            return
        f = self.fc.predict(world.local_hour(now), self.horizon_h, vsoc)
        self._need = np.ceil(self._noisy(f["p90"])) + self.spare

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
        cmds: list[ChargeCommand] = []
        for s in range(world.stations.n):
            if not is_open[s]:
                self._night_plan(world, now, s)
                continue
            if self._night.pop(s, None) is not None:
                self._planned -= set(inv.charging[s]) | set(inv.ready[s])
            waiting = inv.waiting[s]
            if not waiting:
                continue
            if self._need is None:
                cmds += self._plug(world, now, s, len(inv.free_chargers[s]))
                continue
            ignored = [b for b in waiting if not self.complies(b)]
            free = len(inv.free_chargers[s])
            got = self._plug(world, now, s, free, ignored) if ignored else []
            have = len(inv.ready[s]) + len(inv.charging[s]) + len(got)
            limit = min(int(self._need[s]) - have, free - len(got))
            cmds += got
            if limit > 0:
                cmds += self._plug(world, now, s, limit, [b for b in waiting if self.complies(b)])
        cmds += self._release(world, now)
        return cmds

    # ---------------------------------------------------------------- overnight

    def _night_plan(self, world: World, now: datetime, s: int) -> None:
        h = world.local_hour(now)
        opening = now + timedelta(hours=(float(world.open_h[s]) - h) % 24.0)
        prev = self._night.get(s)
        if prev is not None and abs((opening - prev).total_seconds()) < 3600:
            return
        self._night[s] = opening
        inv = world.inventory
        packs = sorted(
            (b for b in inv.waiting[s] if self.complies(b)), key=lambda b: -world.soc[b]
        )  # shortest charge first
        if self.fc is not None and self.fc.days:
            f = self.fc.predict(float(world.open_h[s]), self.horizon_h, None, live=False)
            need = int(np.ceil(self._noisy(f["p90"][s : s + 1])[0])) + self.spare
            packs = packs[: max(0, need - len(inv.ready[s]))]
        if not packs:
            return
        n_chg = len(inv.free_chargers[s]) + len(inv.charging[s])
        ready_by = (opening - timedelta(hours=self.margin_h)).timestamp()
        socs = [float(world.soc[b]) for b in packs]
        starts = backward_fill(socs, n_chg, ready_by, now.timestamp(), self._hours_from)
        for b, t in zip(packs, starts, strict=True):
            heapq.heappush(self._queue, (datetime.fromtimestamp(t, tz=now.tzinfo), int(b)))

    def _release(self, world: World, now: datetime) -> list[ChargeCommand]:
        cmds: list[ChargeCommand] = []
        free: dict[int, int] = {}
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
