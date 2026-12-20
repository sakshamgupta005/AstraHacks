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

from dataclasses import replace
from datetime import datetime
from statistics import NormalDist
from typing import TYPE_CHECKING

import numpy as np

from bg.common.config import Params
from bg.forecast.model import FleetForecaster, ForecastParams
from bg.scheduler.core import (  # noqa: F401 (re-exports used by tests)
    Z90,
    SchedulerConfig,
    StationState,
    cover_packs,
    hours_to_full_table,
    latest_starts,
    need_prob,  # noqa: F401  (re-exported for older imports)
    plan_station,
    valve_needed,
)
from bg.sim.policies.base import ChargeCommand
from bg.sim.policies.baseline import BaselinePolicy

if TYPE_CHECKING:
    from bg.sim.world import World


class OvernightScheduler(BaselinePolicy):
    name = "scheduler"

    def __init__(self, params: Params, compliance: float | None = None):
        super().__init__(params)
        self.params = params
        self.cfg = SchedulerConfig.from_params(params)
        self.lookahead = int(params("scheduler.lookahead_h"))
        self.noise = float(params("scheduler.forecast_noise_frac"))
        self.intent_weight = float(params("loyalty.intent_forecast_weight"))  # 0 = off
        self.compliance = float(
            params("scheduler.compliance") if compliance is None else compliance
        )
        if self.compliance < 1.0:
            self.name = f"advisory{round(self.compliance * 100)}"
        self.refresh_s = float(params("forecast.refresh_min")) * 60.0
        self.cfg_full = float(params("charging.full_soc_pct"))
        self.morning_floor = bool(params("scheduler.morning_floor"))
        # Session 10 guardrail (fix 1): P-quantile protection through each rush window
        self.rush_q = float(params("scheduler.rush_protect_q"))
        self.rush_ratio = float(params("scheduler.rush_ratio"))
        self.rush_adds = 0
        # fix 2: no partial pack when a full one is this many minutes away (0 = off)
        self.partial_headroom_min = float(params("scheduler.partial_headroom_min"))
        self.zero_holdback = bool(params("scheduler.zero_holdback"))  # A/A check
        # fix 3: higher cover quantile only at stations flagged high-risk (0 = off)
        self.risk_q = float(params("scheduler.risk_quantile"))
        self.risk_top = float(params("scheduler.risk_top_share"))
        self.risk_flags = 0
        self.valve_on: set[int] = set()  # stations in charge-everything-now (ADR 011)
        self.valve_log: list[dict] = []  # each switch with its reason ("because" text)
        self.notice_hour = float(params("scheduler.evening_notice_hour"))
        self._notice_day = -1
        self.notices: list[dict] = []  # evening notices queued (voice in Session 9)
        self.staging = bool(params("staging.enabled"))
        self.stage_level = float(params("staging.level_pct"))
        self.fc: FleetForecaster | None = None
        self._active = False  # False until the forecast has history: baseline behaviour
        self._next_refresh = -np.inf
        self._queue: dict[int, list[tuple[float, int]]] = {}  # station -> (start, pack)
        self._planned: set[int] = set()
        self._comply: dict[int, bool] = {}
        self._rng: np.random.Generator | None = None
        # fallback ("charge everything now") by (station, local day, local hour)
        self.fallback_hours: set[tuple[int, int, int]] = set()
        self.planned_hours: set[tuple[int, int, int]] = set()
        self.service_hours: set[tuple[int, int, int]] = set()
        self.fallback_now_hours: set[tuple[int, int, int]] = set()  # bound in the first hour
        self._fc_log: list[tuple[float, np.ndarray]] = []  # (elapsed s, P50 next hour)
        self._swap_log: list[tuple[float, int]] = []  # (elapsed s, station)
        self.t1 = bool(params("scheduler.t1_live_arrivals"))
        self.t1_ratio = float(params("scheduler.t1_busy_ratio"))
        self.t1_moves = 0
        self.arrival_log: list[tuple] = []  # hourly (elapsed s, drivers, habit h, live h)
        self._arr_hour = -1
        self._pause: list[int] = []
        self.t2_pauses: list[tuple[float, int]] = []  # (elapsed s, station)
        self._paused_at: dict[int, float] = {}
        self.t2_pause_min = 0.0  # minutes paused packs waited before restarting
        # Session 8: booked arrivals (bookings, standing slots) from the nudge engine,
        # (station, hour from now) -> packs; near-certain demand, kept out of the P50 stream
        self.firm: np.ndarray | None = None
        # Session A: shared reserve across nearby shops; field-team flags (ADR 019)
        self.shared_km = float(params("scheduler.shared_reserve_km"))
        self.field_ratio = float(params("scheduler.field_ratio"))
        self.field_hours: set[tuple[int, int, int]] = set()
        self.clusters: list[list[int]] = []
        self._cfg_s: dict[int, SchedulerConfig] = {}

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
            self._packs_seen = np.zeros(world.stations.n)
            self._packs_paired = np.zeros(world.stations.n)
            self._last_swap_key = None
            self._early_seen = np.zeros(world.drivers.n, dtype=np.int32)
            self._seen_open = np.zeros(world.stations.n, dtype=bool)
            self._open_day = -1
            self._early_day = np.full(world.drivers.n, -1)
            if self.shared_km > 0:  # union of shops within shared_km of each other
                st = world.stations
                d = (
                    np.hypot(
                        st.lat[:, None] - st.lat[None], (st.lon[:, None] - st.lon[None]) * 0.877
                    )
                    * 111.0
                )
                lab = list(range(st.n))
                for i in range(st.n):
                    for j in range(i + 1, st.n):
                        if d[i, j] <= self.shared_km:
                            a, b = lab[i], lab[j]
                            lab = [a if x == b else x for x in lab]
                groups: dict[int, list[int]] = {}
                for i, g in enumerate(lab):
                    groups.setdefault(g, []).append(i)
                self.clusters = [g for g in groups.values() if len(g) > 1]

    def hours_to_full(self, soc: float) -> float:
        return self.cfg.hours_to_full(soc)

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
        # Pairs, learned from the swap records: two packs to one driver at one station in
        # the same instant are an e-rickshaw pair (Simulation v2).
        key = (driver, station, now)
        self._packs_seen[station] += 1
        if driver is not None and key == self._last_swap_key:
            self._packs_paired[station] += 2
        self._last_swap_key = key
        if driver is not None:
            self._swap_log.append(((now - world.start_ts).total_seconds(), station))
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
        self._track_early(world, now)
        self._active = bool(self.fc.days) and not self.zero_holdback
        if not self._active:
            return
        intents = (
            world.loyalty.forecast_intents(now)
            if world.loyalty is not None and self.intent_weight > 0
            else None
        )
        clean = self.fc.hourly(world.local_hour(now), self.lookahead, vsoc, intents)
        hab, live, ratio = self.fc.arrivals(vsoc)
        hr = int(el // 3600)
        if hr != self._arr_hour:  # hourly arrival log (evaluation of T1)
            self._arr_hour = hr
            idx = np.nonzero(np.isfinite(hab))[0]
            self.arrival_log.append(
                (el, idx, hab[idx].astype(np.float32), live[idx].astype(np.float32))
            )
        if self.t1:  # T1: a driver draining fast today arrives earlier than his habit says
            L = clean.shape[1]
            for d in np.nonzero(np.nan_to_num(ratio) > self.t1_ratio)[0]:
                sl, sh = int(live[d]), int(hab[d])
                if sl < 1 or sl >= min(sh, L):
                    continue
                s = int(self.fc.station[d])
                amt = 1.0 + self.pair_share(s)
                clean[s, sl] += amt
                if sh < L:
                    clean[s, sh] = max(clean[s, sh] - amt, 0.0)
                self.t1_moves += 1
        for c in world.known_closures(now):  # pre-charge the neighbour of a closed station
            s, nb = c["station"], int(world.stations.nearest_other[c["station"]])
            for k in range(clean.shape[1]):
                t0 = now.timestamp() + 3600.0 * k
                if c["start"].timestamp() < t0 + 3600.0 and t0 < c["end"].timestamp():
                    clean[nb, k] += clean[s, k]
                    clean[s, k] = 0.0
        # Seen shut in its posted hours (closed day, surprise closure): its drivers go to the
        # neighbour, so plan the neighbour for the next two hours (ADR 011).
        # A station not seen open at all today, half an hour into its hours, is closed for
        # the day: its whole day moves (ADR 012).
        h = world.local_hour(now)
        day = self._local_day(world, now)
        if day != self._open_day:
            self._open_day, self._seen_open[:] = day, False
        is_open = world.open_mask(now)
        self._seen_open |= is_open
        shut = ((world.open_h <= h) & (h < world.close_h)) & ~is_open
        for s in np.nonzero(shut)[0]:
            nb = int(world.stations.nearest_other[s])
            n = clean.shape[1] if (not self._seen_open[s] and h >= world.open_h[s] + 0.5) else 2
            clean[nb, :n] += clean[s, :n]
            clean[s, :n] = 0.0
        if self.morning_floor:
            self._morning_floor(world, now, clean)
        if self.rush_q > 0:
            self._rush_floor(world, now, clean)
        self._evening_notices(world, now)
        self._fc_log.append((el, clean[:, 0].copy()))
        if self.firm is not None:  # booked drivers are in the habit stream too: move them
            L = min(clean.shape[1], self.firm.shape[1])
            clean[:, :L] = np.maximum(clean[:, :L] - self.firm[:, :L], 0.0)
        prof = self._noisy(clean)
        self._shared(prof)
        if self.risk_q > 0:
            self._risk_stations(world)
        self._field(world, now, prof)
        self._valve(world, now, clean)
        self._queue = {
            s: self._deadline_plan(world, now, s, prof[s]) for s in range(world.stations.n)
        }
        if self.cfg.t2_start > 0:
            self._t2_pauses(world, now, prof)

    def _shared(self, prof: np.ndarray) -> None:
        """Shared reserve: a cluster's spare (pooled P90 above the P50s) sits at its
        busiest shop; the others cover their P50 and nearby drivers are steered over."""
        self._cfg_s = {}
        for g in self.clusters:
            m = prof[g].sum(axis=1)
            v = self.cfg.phi * m + self.cfg.phi0
            h = g[int(np.argmax(m))]
            z_h = self.cfg.z * float(np.sqrt(v.sum())) / float(np.sqrt(v[g.index(h)]))
            for s in g:
                self._cfg_s[s] = replace(self.cfg, z=z_h if s == h else 0.0)

    def _field(self, world: World, now: datetime, prof: np.ndarray) -> None:
        """Field-team call (dashboard only, no money): outside the safety valve, a station
        charging more than field_ratio x its forecast need over the planning window."""
        key_d, key_h = self._local_day(world, now), int(world.local_hour(now))
        firm = 0.0 if self.firm is None else self.firm.sum(axis=1)
        for s in range(world.stations.n):
            if s in self.valve_on:
                continue
            n = len(world.inventory.charging[s])
            need = float(prof[s].sum()) + (0.0 if np.isscalar(firm) else float(firm[s]))
            if n > self.field_ratio * max(need, 1.0):
                self.field_hours.add((s, key_d, key_h))

    def _t2_pauses(self, world: World, now: datetime, prof: np.ndarray) -> None:
        """T2: a charging spare (beyond the cover) whose chance of being needed within its
        remaining charge time has fallen below the stop threshold is paused."""
        inv = world.inventory
        el = (now - world.start_ts).total_seconds()
        is_open = world.open_mask(now)
        W = self.cfg.hours_to_full(self.cfg.typical_return_soc)
        for s in np.nonzero(is_open)[0]:
            ch = sorted(
                (b for b in inv.charging[s] if b in self._planned and self.complies(b)),
                key=lambda b: -float(world.soc[b]),
            )
            if not ch:
                continue
            cover = cover_packs(prof[s], W, self.pair_share(s), self.cfg)
            rank = len(inv.ready[s]) + len(inv.charging[s]) - len(ch)
            for b in ch:
                rank += 1
                if rank <= cover:
                    continue
                h = self.cfg.hours_to_full(float(world.soc[b]))
                if need_prob(prof[s], h, rank, self.cfg) < self.cfg.t2_stop:
                    self._pause.append(b)
                    self._paused_at[b] = el
                    self.t2_pauses.append((el, int(s)))

    def _valve(self, world: World, now: datetime, prof: np.ndarray) -> None:
        """Look one charge time ahead: packs full now or finishing within a charge time
        (H, from a typical return) must cover P90 arrivals over those H hours plus one;
        otherwise waiting can no longer catch up, so charge everything now."""
        inv = world.inventory
        H = self.cfg.hours_to_full(self.cfg.typical_return_soc)
        k = max(1, int(np.ceil(H)))
        for s in range(world.stations.n):
            full = sum(1 for b in inv.ready[s] if world.soc[b] >= self.cfg_full)
            soon = sum(
                1 for b in inv.charging[s] if self.cfg.hours_to_full(float(world.soc[b])) <= H
            )
            firm = 0.0 if self.firm is None else float(self.firm[s, :k].sum())
            on, why = valve_needed(
                full + soon,
                float(prof[s, :k].sum()) + firm,
                self.pair_share(s),
                self._cfg_s.get(s, self.cfg),
            )
            why = why.replace("next hour", f"next {k} h (incl. packs on charge)")
            if on != (s in self.valve_on):
                (self.valve_on.add if on else self.valve_on.discard)(s)
                self.valve_log.append(
                    {
                        "ts": now.isoformat(),
                        "station": world.station_ids[s],
                        "valve": "on" if on else "off",
                        "because": why,
                    }
                )

    MORNING = ((6, 1.0), (7, 1.0), (8, 0.5))  # 06:00-08:30, local

    def _window_counts(self) -> np.ndarray:
        """Packs handed out in 06:00-08:30 on each recent day, (n_s, days)."""
        days = np.stack(self.fc.days, axis=1)  # (n_s, days, 24)
        return sum(w * days[:, :, h] for h, w in self.MORNING)

    def _morning_floor(self, world: World, now: datetime, prof: np.ndarray) -> None:
        """24-hour stations: hold the busiest recent 06:00-08:30 window ready (ADR 010).
        The habit forecast averages days; the morning rush is short and, before stations
        open at 8, everyone who starts early lands on the few 24-hour stations."""
        if not self.fc.days:
            return
        h0 = int(world.local_hour(now))
        hours = (h0 + np.arange(prof.shape[1])) % 24
        slots = [k for k in range(prof.shape[1]) if hours[k] in (6, 7, 8)]
        if not slots or slots[0] == 0 and h0 >= 6:
            return  # the window has started: nothing left to prepare
        target = self._window_counts().max(axis=1)
        for s in np.nonzero(world.is24)[0]:
            have = sum(prof[s, k] * dict(self.MORNING)[int(hours[k])] for k in slots)
            if target[s] > have:
                prof[s, slots[0]] += target[s] - have

    def _rush_floor(self, world: World, now: datetime, prof: np.ndarray) -> None:
        """Guardrail fix 1 (Session 10): through the next rush window a station holds the
        rush_q quantile of its demand, whatever the reserve dial. Rush hours come from
        Guardian's own swap history: recent mean handouts >= rush_ratio x the station's mean
        over hours with any handouts. Adds the gap at the window's first slot."""
        if not self.fc.days:
            return
        mean_h = np.stack(self.fc.days, axis=1).mean(axis=1)  # (n_s, 24)
        act = mean_h > 0
        base = (mean_h * act).sum(axis=1) / np.maximum(act.sum(axis=1), 1)
        rush = act & (mean_h >= self.rush_ratio * base[:, None])
        L = prof.shape[1]
        hours = (int(world.local_hour(now)) + np.arange(L)) % 24
        z_hi = float(NormalDist().inv_cdf(self.rush_q))
        for s in range(prof.shape[0]):
            cfg = self._cfg_s.get(s, self.cfg)
            r = rush[s, hours]
            if cfg.z >= z_hi or not r.any():
                continue
            k0 = int(np.argmax(r))
            k1 = k0
            while k1 + 1 < L and r[k1 + 1]:
                k1 += 1
            m = float(prof[s, : k1 + 1].sum())
            sd = float(np.sqrt(cfg.phi * m + cfg.phi0))
            extra = np.ceil(m + z_hi * sd) - np.ceil(m + cfg.z * sd)
            if extra > 0:
                prof[s, k0] += extra
                self.rush_adds += 1

    def _risk_stations(self, world: World) -> None:
        """Guardrail fix 3 (Session 10): a station is high-risk when its forecast rush-hour
        demand per charger (Guardian's own swap history, same rush definition as fix 1) is
        in the top risk_top share of stations; there the cover quantile is raised to risk_q."""
        if not self.fc.days:
            return
        mean_h = np.stack(self.fc.days, axis=1).mean(axis=1)
        act = mean_h > 0
        base = (mean_h * act).sum(axis=1) / np.maximum(act.sum(axis=1), 1)
        rush = act & (mean_h >= self.rush_ratio * base[:, None])
        n_ch = np.asarray(world.stations.n_chargers, dtype=float)
        load = np.where(rush, mean_h, 0.0).max(axis=1) / np.maximum(n_ch, 1.0)
        cut = np.quantile(load, 1.0 - self.risk_top)
        z = float(NormalDist().inv_cdf(self.risk_q))
        for s in np.flatnonzero((load >= cut) & (load > 0)):
            c = self._cfg_s.get(int(s), self.cfg)
            if c.z < z:
                self._cfg_s[int(s)] = replace(c, z=z)
                self.risk_flags += 1

    def _evening_notices(self, world: World, now: datetime) -> None:
        """At 20:00, queue a notice to early-shift drivers whose registered station opens
        after their first trips (early shift learned from vehicle telemetry: moving before
        the station opens on recent days)."""
        day, h = self._local_day(world, now), world.local_hour(now)
        if day == self._notice_day or h < self.notice_hour or not self.fc.days:
            return
        self._notice_day = day
        home = world.drivers.home
        early = self._early_seen >= 2
        open_h = world.open_h
        target = self._window_counts().max(axis=1)
        for drv in np.nonzero(early & ~world.is24[home])[0].tolist():
            s = int(home[drv])
            z = int(world.nearest_24h[s])
            if z < 0:
                continue
            self.notices.append(
                {
                    "driver": world.driver_ids[drv],
                    "day": day,
                    "kind": "evening_notice",
                    "text": f"{world.station_ids[s]} opens at {int(open_h[s])}. Swap tonight at "
                    f"{world.station_ids[s]}, or 24-hour station {world.station_ids[z]} "
                    f"will have {int(target[z])} ready at 6:30.",
                }
            )

    def _track_early(self, world: World, now: datetime) -> None:
        h = world.local_hour(now)
        if 4.0 <= h < 8.0 and self.fc.active is not None:
            day = self._local_day(world, now)
            open_late = world.open_h[world.drivers.home] > h
            new = self.fc.active & open_late & (self._early_day != day)
            self._early_seen[new] += 1
            self._early_day[new] = day

    def station_state(self, world: World, now: datetime, s: int) -> StationState:
        inv = world.inventory
        comply = [b for b in inv.waiting[s] if self.complies(b)]
        return StationState(
            now_ts=now.timestamp(),
            n_chargers=int(world.stations.n_chargers[s]),
            n_ready=len(inv.ready[s]),
            charging_socs=[float(world.soc[b]) for b in inv.charging[s]],
            waiting=[(b, float(world.soc[b])) for b in comply],
            n_other=len(inv.waiting[s]) - len(comply),
        )

    def pair_share(self, s: int) -> float:
        n = self._packs_seen[s]
        return float(min(self._packs_paired[s] / n, 1.0)) if n >= 10 else 0.0

    def _deadline_plan(self, world: World, now: datetime, s: int, prof: np.ndarray):
        firm = None
        if self.firm is not None and self.firm[s].any():
            firm = np.zeros(len(prof))
            L = min(len(prof), self.firm.shape[1])
            firm[:L] = self.firm[s, :L]
        plan = plan_station(
            self.station_state(world, now, s),
            prof,
            self._cfg_s.get(s, self.cfg),
            self.pair_share(s),
            firm,
        )
        key = (s, self._local_day(world, now), int(world.local_hour(now)))
        self.planned_hours.add(key)
        if plan.mode == "baseline":
            self.service_hours.add(key)  # no spare packs: ran as baseline (ADR 012)
        if plan.mode == "fallback":
            self.fallback_hours.add(key)
            if plan.first_scarce_slot == 0:
                self.fallback_now_hours.add(key)
        return plan.starts

    def forecast_score(self) -> dict:
        """Next-hour forecast vs actual swaps, per station, over every refresh whose hour
        has fully elapsed (and that had history): MAE of P50, share of station-hours where
        actual <= P90."""
        if not self._fc_log or not self._swap_log:
            return {}
        fp = self.fc.fp
        t = np.array([x[0] for x in self._swap_log])
        st = np.array([x[1] for x in self._swap_log])
        order = np.argsort(t)
        t, st = t[order], st[order]
        end = t[-1]
        err, cov, n = 0.0, 0, 0
        for el, p50 in self._fc_log:
            if el + 3600.0 > end:
                break
            m = (t >= el) & (t < el + 3600.0)
            act = np.bincount(st[m], minlength=p50.size)
            p90 = p50 + Z90 * np.sqrt(fp.phi * p50 + fp.phi0)
            err += float(np.abs(act - p50).sum())
            cov += int((act <= p90).sum())
            n += p50.size
        return {
            "forecast_station_hours": n,
            "forecast_mae": round(err / max(n, 1), 4),
            "forecast_p90_coverage": round(cov / max(n, 1), 4),
        }

    def stats(self) -> dict:
        """Station-hours (planned at least once) that fell into the fallback."""
        by_station: dict[int, int] = {}
        for s, _, _ in self.fallback_hours:
            by_station[s] = by_station.get(s, 0) + 1
        return self.forecast_score() | {
            "planned_station_hours": len(self.planned_hours),
            "fallback_station_hours": len(self.fallback_hours),
            "fallback_station_hours_bound_now": len(self.fallback_now_hours),
            "field_team_station_hours": len(self.field_hours),
            "field_team_station_days": len({(s, d) for s, d, _ in self.field_hours}),
            "shared_clusters": [[int(x) for x in g] for g in self.clusters],
            "fallback_by_station": dict(sorted(by_station.items())),
            "fallback_by_local_hour": [
                sum(1 for k in self.fallback_hours if k[2] == h) for h in range(24)
            ],
        }

    # ---------------------------------------------------------------- policy

    def pause_charging(self, world: World, now: datetime) -> list[int]:
        self._setup(world)
        if self.zero_holdback:
            return []
        inv = world.inventory
        out = []
        for s in np.nonzero(~world.open_mask(now))[0]:
            for b in inv.charging[s]:
                if b not in self._planned and self.complies(b):
                    out.append(b)
        if self._pause:
            ch = world.inventory.charging
            out += [b for b in self._pause if world.station[b] >= 0 and b in ch[world.station[b]]]
            self._pause = []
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
            if s in self.valve_on:  # baseline behaviour (charge everything now) until recovered
                if is_open[s]:
                    cmds += self._plug(world, now, s, free)
                continue
            q = self._queue.get(s, [])
            while q and free > 0 and q[0][0] <= t:
                _, b = q.pop(0)
                if world.station[b] != s or b not in inv.waiting[s]:
                    continue
                cmds.append(ChargeCommand(b, self.c_rate, self.target))
                self._planned.add(b)
                if b in self._paused_at:
                    self.t2_pause_min += (
                        t - world.start_ts.timestamp() - self._paused_at.pop(b)
                    ) / 60.0
                free -= 1
            if self.staging and free > 0:
                cmds += self._stage(world, s, free, t, q, cmds)
        return cmds

    def _stage(self, world: World, s: int, free: int, t: float, q, taken) -> list[ChargeCommand]:
        """ADR 007 experiment: charge idle packs to a mid level and hold them there. Only on
        chargers not needed by packs due within the next hour, so a JIT start never waits."""
        free -= sum(1 for start, _ in q if start <= t + 3600.0)
        busy = {c.battery for c in taken}
        out = []
        for b in world.inventory.waiting[s]:
            if free <= 0:
                break
            if b in busy or world.soc[b] >= self.stage_level - 0.5 or not self.complies(b):
                continue
            out.append(ChargeCommand(b, self.c_rate, self.stage_level))
            self._planned.add(b)
            free -= 1
        return out
