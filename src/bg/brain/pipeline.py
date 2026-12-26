"""Observe -> forecast -> propose -> shield -> act, around any proposer.

`BrainPolicy(proposer, params, flags)` is a charging policy that wraps a proposer (today:
Guardian's OvernightScheduler; later Codex's learned model, see
docs/brain/proposer_interface.md). With every flag off it returns the proposer's plan
unchanged. Flags (all default False):

    shield      pipeline step 4: add charging when a station would fall below its floor
    b1_fallback stale data / forecast drift -> station charges like today until it recovers
    b2_conformal calibrated bands for the shield floor (else uncalibrated Poisson-style band)
    b3_newsvendor per-station, per-hour floor quantile q* from costs (else q = 0.90)
    b5_cold     cold-charging guard (CHARGE_WARM / HOLD_COLD)
    b6_heat     heat guard: drop starts not needed in the hottest hours (HOLD_HOT)
    b8_surprise event-triggered replan when arrivals surprise the forecast
    b11_tariff  time-of-day price hook (no effect: flat tariff)
    lost_demand demand history also counts observable lost demand (failed visits, the
                missing share of partial packs, drivers redirected away or leaving the
                queue), so stockout hours are not undercounted
    mpc         Lane A scenario-MPC: per station, charging starts come from a scenario MILP
                (src/bg/brain/mpc) instead of the proposer; replanned every refresh_min;
                the shield (if on) still checks the result
    rush_lock   level 4R: inside a station's forecast rush window (rush hours from Guardian's
                own swap history, plus a 2 h charge lead) it charges like the baseline
                (every waiting pack as soon as a charger is free); the shield, if on, acts
                only inside the window; outside it the proposer is unchanged

Reads only what Guardian may read: inventory, pack charge and temperature (telemetry),
charger counts, opening hours, ambient weather, its own swap records.
"""

from __future__ import annotations

from collections import Counter, deque
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from bg.brain.forecast import StationForecaster, sample_demand_scenarios
from bg.brain.rules import (
    Q_CAP,
    Costs,
    LowT,
    Tariff,
    cold_decision,
    critical_fractile,
    drifted,
    heat_hold,
    hold_cost_per_hour,
    hours_until_used,
    km,
    stale,
)
from bg.brain.shield import StationView, hours_to_full, shield_station
from bg.ledger.estimator import EstimatorParams
from bg.sim.policies.base import ChargeCommand

FLAGS = (
    "shield",
    "b1_fallback",
    "b2_conformal",
    "b3_newsvendor",
    "b5_cold",
    "b6_heat",
    "b8_surprise",
    "b11_tariff",
    "lost_demand",
    "mpc",
    "rush_lock",
)
HORIZON_H = 3  # ASSUMPTION: shield look-ahead (2-3 h in the brief)
FALLBACK_H = 2.0  # ASSUMPTION: hours a station stays on today's behaviour after a trigger


class BrainPolicy:
    def __init__(
        self,
        proposer: Any,
        params: Any,
        flags: dict[str, bool] | None = None,
        costs: Costs | None = None,
        record: bool = False,
        mpc_log_dir: str | Path | None = None,
        mpc_run_id: str | None = None,
    ):
        self.proposer = proposer
        self.b_flags = {k: bool((flags or {}).get(k, False)) for k in FLAGS}
        self.b_ep = EstimatorParams.from_params(params)
        self.b_costs = costs or Costs(pack_rupees=float(params("ledger.money.pack_cost_rupees")))
        self.b_lowt = LowT(ea=float(params("aging.cycle_low_t.ea_j_per_mol")))
        self.b_tariff = Tariff()
        self.b_full = float(params("charging.full_soc_pct"))
        self.b_c_rate = float(params("charging.default_c_rate"))
        self.b_target = float(params("charging.baseline_target_soc_pct"))
        self.b_fc: StationForecaster | None = None
        self.b_codes: Counter = Counter()
        self.b_log: deque = deque(maxlen=5000)  # (iso time, station, code, detail)
        self.b_fallback_until: dict[int, float] = {}
        self.b_last_swap: dict[int, float] = {}
        self.b_q_used: list[np.ndarray] = []  # q* per open station, per step (B3)
        self.b_cap_binds = 0  # station-steps where q* hit Q_CAP
        self.b_alt_share: list[float] = []
        self.b_dist: np.ndarray | None = None
        # passive recorder (decides nothing): full packs held and their wear cost by hour
        self.b_record = record
        self.b_held_h = np.zeros(24)
        self.b_wear_h = np.zeros(24)
        self.b_swaps_h = np.zeros(24)
        self.b_params = params
        self.b_mpc = None  # MPCPlanner, built on first use
        self.b_mpc_next: dict[int, float] = {}
        self.b_mpc_every = float(params("forecast.refresh_min")) * 60.0
        self.b_mpc_log_dir = mpc_log_dir
        self.b_mpc_run_id = mpc_run_id
        if mpc_log_dir is not None:
            from bg.brain.mpc.planner import prepare_log_paths

            prepare_log_paths(mpc_log_dir, mpc_run_id)  # fail before simulation starts
        # passive forecast check (decides nothing): hourly P50 / P90 per station vs completed
        # swaps + observable lost demand, kept in every arm so arms score on the same target
        self.b_eval_pred: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
        self.b_eval_act: Counter = Counter()
        self.b_eval_lost: Counter = Counter()

    # proposer attributes (stats, forecasts, pair shares) stay reachable
    def __getattr__(self, name: str) -> Any:
        return getattr(self.proposer, name)

    def _note(self, now: datetime, s: int, code: str, detail: str = "") -> None:
        self.b_codes[code] += 1
        self.b_log.append((now.isoformat(), s, code, detail))

    # ------------------------------------------------------------------ policy API
    def pick_handout(self, world: Any, station: int) -> int | None:
        return self.proposer.pick_handout(world, station)

    def pause_charging(self, world: Any, now: datetime) -> list[int]:
        return self.proposer.pause_charging(world, now)

    def on_swap(self, world, station, now, driver=None, soc_in=None, b_in=None) -> None:
        self.proposer.on_swap(world, station, now, driver, soc_in, b_in)
        if self.b_fc is None:
            self.b_fc = StationForecaster(int(world.stations.n))
        day, hour = self._clock(world, now)
        self.b_fc.observe(int(station), day, hour)
        self.b_eval_act[day, hour, int(station)] += 1
        self.b_last_swap[int(station)] = now.timestamp()
        self.b_swaps_h[hour] += 1

    def on_lost_demand(self, world, station, now, kind: str, amount: float) -> None:
        """Observable lost demand from the shop or app (world._tell_lost). Counted in the
        forecaster's history only with the `lost_demand` flag."""
        day, hour = self._clock(world, now)
        self.b_eval_lost[day, hour, int(station)] += float(amount)
        if not self.b_flags["lost_demand"]:
            return
        if self.b_fc is None:
            self.b_fc = StationForecaster(int(world.stations.n))
        self.b_fc.observe(int(station), day, hour, amount)
        self.b_codes[f"LOST_{kind.upper()}"] += 1

    def _clock(self, world: Any, now: datetime) -> tuple[int, int]:
        loc = world.local_hour(now)
        day = int(
            ((now - world.start_ts).total_seconds() / 3600.0 + world.tz.total_seconds() / 3600.0)
            // 24
        )
        return day, int(loc)

    def plan_charging(self, world: Any, now: datetime) -> list[ChargeCommand]:
        cmds = list(self.proposer.plan_charging(world, now))
        if self.b_record:
            self._record(world, now)
        if self.b_fc is None:
            return cmds
        day, hour = self._clock(world, now)
        surprise = self.b_fc.roll(day, hour)
        if self.b_fc.ready and (day, hour) not in self.b_eval_pred:
            self.b_eval_pred[day, hour] = (
                self.b_fc.point(hour, 1).copy(),
                self.b_fc.band(hour, 1, 0.90, False).copy(),
            )
        if not any(self.b_flags.values()):
            return cmds
        if self.b_flags["b8_surprise"] and surprise and hasattr(self.proposer, "_next_refresh"):
            self.proposer._next_refresh = -np.inf  # replan at the next step
            for s in surprise:
                self._note(now, s, "REPLAN_SURPRISE")
        if not self.b_fc.ready:
            return cmds
        inv = world.inventory
        t = now.timestamp()
        is_open = world.open_mask(now)
        amb = float(world.weather.ambient_c(now))
        loc = float(world.local_hour(now))
        planned = {c.battery for c in cmds}
        by_st: dict[int, list[ChargeCommand]] = {}
        for c in cmds:
            by_st.setdefault(int(world.station[c.battery]), []).append(c)
        need = self._need(world, hour, amb, is_open)
        rush = self._rush_window(loc) if self.b_flags["rush_lock"] else None
        out: list[ChargeCommand] = []
        for s in range(int(world.stations.n)):
            mine = by_st.get(s, [])
            if not is_open[s]:
                out += mine
                continue
            view = self._view(world, inv, s)
            # B1: stale data or drift -> today's behaviour (charge every waiting pack)
            if self.b_flags["b1_fallback"] and self._fallback(world, now, s, t, hour):
                take = [b for b, _ in view.waiting][: view.free_chargers]
                out += [ChargeCommand(b, self.b_c_rate, self.b_target) for b in take]
                continue
            if rush is not None and rush[s]:
                taken = {c.battery for c in mine}
                cand = [b for b in inv.waiting[s] if b not in taken and b not in planned]
                more = self.proposer._plug(world, now, s, view.free_chargers - len(mine), cand)
                for c in more:
                    planned.add(c.battery)
                out += mine + more
                if more:
                    self._note(now, s, "RUSH_LOCK", f"+{len(more)}")
                self._shield(view, need, s, planned, out, now)
                continue
            if self.b_flags["mpc"]:
                mine = self._mpc_station(world, now, s, mine, amb, t, planned)
            # B6: in the hottest hours drop starts the floor does not need
            hot = self.b_flags["b6_heat"] and heat_hold(amb, loc) and mine
            if hot and view.full + view.soon >= need[s]:
                for c in mine:
                    planned.discard(c.battery)
                self._note(now, s, "HOLD_HOT", f"{len(mine)} starts")
                mine = []
            out += mine
            used = len(mine)
            # B5: cold outside -> charge returned packs while still warm
            if self.b_flags["b5_cold"]:
                n_cold = n_warm = 0
                for b, _soc in view.waiting:
                    if used >= view.free_chargers or b in planned:
                        continue
                    code = cold_decision(amb, float(world.temp[b]), self.b_lowt)
                    if code == "CHARGE_WARM":
                        out.append(ChargeCommand(b, self.b_c_rate, self.b_target))
                        planned.add(b)
                        used += 1
                        n_warm += 1
                    elif code == "HOLD_COLD":
                        n_cold += 1
                if n_warm:
                    self._note(now, s, "CHARGE_WARM", f"{n_warm} packs, amb {amb:.1f} C")
                if n_cold:
                    self._note(now, s, "HOLD_COLD", f"{n_cold} packs, amb {amb:.1f} C")
            # shield: never below the floor over the horizon (with rush_lock: only in the window)
            if not self.b_flags["rush_lock"]:
                self._shield(view, need, s, planned, out, now)
        return out

    def _shield(self, view, need, s, planned, out, now) -> None:
        if not self.b_flags["shield"]:
            return
        add = shield_station(view, need[s], planned, self.b_full, self.b_c_rate, HORIZON_H)
        for b in add:
            out.append(ChargeCommand(b, self.b_c_rate, self.b_target))
            planned.add(b)
        if add:
            self._note(now, s, "SHIELD_OVERRIDE", f"+{len(add)} need {need[s]:.1f}")

    def _rush_window(self, loc: float, lead_h: int = 2) -> np.ndarray:
        """Stations whose forecast rush window covers now: a rush hour (mean handouts >= 1.5x
        the station's mean over its active hours, Guardian's own history) within the next
        `lead_h` hours, so packs charged now are full when the rush starts."""
        m = np.mean(np.stack(self.b_fc.hist), axis=0)  # (stations, 24)
        act = m > 0
        base = np.where(act, m, 0).sum(axis=1) / np.maximum(act.sum(axis=1), 1)
        rush_h = act & (m >= 1.5 * base[:, None])
        h = int(loc)
        return rush_h[:, [(h + k) % 24 for k in range(lead_h + 1)]].any(axis=1)

    # ------------------------------------------------------------------ helpers
    def _need(self, world: Any, hour: int, amb: float, is_open: np.ndarray) -> np.ndarray:
        cal = self.b_flags["b2_conformal"]
        if not self.b_flags["b3_newsvendor"]:
            return self.b_fc.band(hour, HORIZON_H, 0.90, cal)
        c = self.b_costs
        hold = hold_cost_per_hour(self.b_ep, amb, c)
        if self.b_flags["b11_tariff"]:
            hold += 0.0  # flat tariff: holding full costs no extra energy price
        # Co: the marginal pack (one above the expected demand over the horizon) sits full
        # until forecast demand reaches it, capped at the next plan revision
        n_h = int(c.max_hold_h)
        rates = self.b_fc.rates_ahead(hour, n_h)
        marg = np.ceil(rates[:, :HORIZON_H].sum(axis=1)) + 1.0
        hours = np.array(
            [hours_until_used(rates[s], marg[s], c.max_hold_h) for s in range(self.b_fc.n)]
        )
        # Cu: cheaper where a less-loaded open station is within easy reach (nudge strain)
        alt = self._alternative(world, is_open)
        cu = c.stockout_rupees * np.where(alt, c.alt_discount, 1.0)
        raw = np.array([critical_fractile(cu[s], hold * hours[s]) for s in range(self.b_fc.n)])
        binds = (raw >= Q_CAP) & is_open
        self.b_cap_binds += int(binds.sum())
        q = np.clip(raw, 0.5, Q_CAP)
        self.b_q_used.append(q[is_open])
        self.b_alt_share.append(float(alt[is_open].mean()) if is_open.any() else 0.0)
        return self.b_fc.band(hour, HORIZON_H, q, cal)

    def _alternative(self, world: Any, is_open: np.ndarray) -> np.ndarray:
        st = world.stations
        n = int(st.n)
        if self.b_dist is None:
            lat, lon = np.asarray(st.lat, float), np.asarray(st.lon, float)
            self.b_dist = np.stack([km(lat[i], lon[i], lat, lon) for i in range(n)])
        soc, inv = world.soc, world.inventory
        full = np.array([sum(1 for b in inv.ready[s] if soc[b] >= self.b_full) for s in range(n)])
        ok = is_open & (full >= self.b_costs.alt_min_full)
        near = (self.b_dist <= self.b_costs.alt_radius_km) & ~np.eye(n, dtype=bool)
        return (near & ok[None, :]).any(axis=1)

    def _record(self, world: Any, now: datetime) -> None:
        soc, inv = world.soc, world.inventory
        n_full = sum(
            1 for s in range(int(world.stations.n)) for b in inv.ready[s] if soc[b] >= self.b_full
        )
        h = int(world.local_hour(now))
        amb = float(world.weather.ambient_c(now))
        self.b_held_h[h] += n_full
        self.b_wear_h[h] += n_full * hold_cost_per_hour(self.b_ep, amb, self.b_costs)

    def _view(self, world: Any, inv: Any, s: int) -> StationView:
        soc = world.soc
        full = sum(1 for b in inv.ready[s] if soc[b] >= self.b_full)
        soon = sum(
            1
            for b in inv.charging[s]
            if hours_to_full(float(soc[b]), self.b_full, self.b_c_rate) <= HORIZON_H
        )
        return StationView(
            full=full,
            soon=soon,
            waiting=[(int(b), float(soc[b])) for b in inv.waiting[s]],
            free_chargers=len(inv.free_chargers[s]),
        )

    def _mpc_station(self, world, now, s, mine, amb, t, planned) -> list[ChargeCommand]:
        """Replace the proposer's starts at station s with the scenario plan's first step.
        Starts the staff make against the advice (non-complying packs) are kept."""
        if self.b_mpc is None:
            from bg.brain.mpc.planner import MPCPlanner

            self.b_mpc = MPCPlanner(
                self.b_params,
                costs=self.b_costs,
                log_dir=self.b_mpc_log_dir,
                run_id=self.b_mpc_run_id,
            )
        comply = getattr(self.proposer, "complies", lambda b: True)
        keep = [c for c in mine if not comply(c.battery)]
        for c in mine:
            if c not in keep:
                planned.discard(c.battery)
        if t < self.b_mpc_next.get(s, -np.inf) or not len(world.inventory.free_chargers[s]):
            return keep
        self.b_mpc_next[s] = t + self.b_mpc_every
        picks = self.b_mpc.plan_station(world, now, self.b_fc, s, amb)
        if picks is None:  # solve failed: the proposer's plan stands
            self._note(now, s, "MPC_FALLBACK")
            for c in mine:
                planned.add(c.battery)
            return mine
        busy = {c.battery for c in keep}
        free = len(world.inventory.free_chargers[s]) - len(keep)
        new = [b for b in picks if b not in busy][: max(free, 0)]
        for b in new:
            planned.add(b)
        return keep + [ChargeCommand(b, self.b_c_rate, self.b_target) for b in new]

    def _fallback(self, world: Any, now: datetime, s: int, t: float, hour: int) -> bool:
        if self.b_fallback_until.get(s, -np.inf) > t:
            return True
        exp1 = float(self.b_fc.point(hour, 2)[s])
        mins = (t - self.b_last_swap.get(s, t)) / 60.0
        band = float(self.b_fc.q_resid(0.95, 1)[s])
        code = None
        if stale(mins, exp1):
            code = "FALLBACK_STALE_DATA"
        elif drifted(list(self.b_fc.resid[s]), band):
            code = "FALLBACK_DRIFT"
        if code:
            self.b_fallback_until[s] = t + FALLBACK_H * 3600.0
            self._note(now, s, code)
            return True
        return False

    def sample_demand_scenarios(self, station_ids, start, horizon_h, n, seed):
        """Codex's scenario API: N demand paths per station from Guardian's own forecast
        (bg.brain.forecast.sample_demand_scenarios); `start` = local hour."""
        if self.b_fc is None:
            raise RuntimeError("no swap records yet: the forecast is empty")
        return sample_demand_scenarios(self.b_fc, station_ids, start, horizon_h, n, seed)

    def brain_summary(self) -> dict:
        qs = np.concatenate(self.b_q_used) if self.b_q_used else np.zeros(0)
        out = {
            "flags": self.b_flags,
            "codes": dict(self.b_codes),
            "coverage_p90": self.b_fc.coverage() if self.b_fc else None,
            "costs": vars(self.b_costs) if hasattr(self.b_costs, "__dict__") else None,
        }
        if qs.size:
            out["q_star"] = {
                "p10": float(np.quantile(qs, 0.1)),
                "median": float(np.median(qs)),
                "p90": float(np.quantile(qs, 0.9)),
                "cap_share": float((qs >= Q_CAP).mean()),
                "cap_binds": self.b_cap_binds,
                "alt_share": float(np.mean(self.b_alt_share)),
            }
        if self.b_mpc is not None:
            out["mpc"] = self.b_mpc.timing()
        if self.b_eval_pred and self.b_fc is not None and self.b_fc.hist:
            m = np.mean(np.stack(self.b_fc.hist), axis=0)
            act = m > 0
            base = np.where(act, m, 0).sum(axis=1) / np.maximum(act.sum(axis=1), 1)
            rush_h = act & (m >= 1.5 * base[:, None])
            err, cov = [], []
            for (d, h), (p50, p90) in self.b_eval_pred.items():
                for st in np.flatnonzero(rush_h[:, h]):
                    y = self.b_eval_act[d, h, st] + self.b_eval_lost[d, h, st]
                    err.append(abs(p50[st] - y))
                    cov.append(y <= p90[st])
            out["rush_forecast"] = {
                "station_hours": len(err),
                "mae_p50": float(np.mean(err)) if err else None,
                "p90_coverage": float(np.mean(cov)) if cov else None,
                "lost_total": float(sum(self.b_eval_lost.values())),
            }
        if self.b_record:
            out["by_hour"] = {
                "full_held": self.b_held_h.round(1).tolist(),
                "wear_rupees": self.b_wear_h.round(3).tolist(),
                "swaps": self.b_swaps_h.tolist(),
            }
        return out
