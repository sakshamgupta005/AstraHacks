"""Scenario-MPC planner (Lane A): per station, plan charging starts against N demand
scenarios from Guardian's own forecast, apply only the packs that start now, replan at
Guardian's normal interval. Reads only the guarded world view (inventory, pack charge,
charger counts, opening hours, ambient weather) and Guardian's forecaster.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from bg.brain.forecast import StationForecaster, sample_demand_scenarios
from bg.brain.mpc.model import Knobs, StationState, build, solve
from bg.brain.rules import Costs, hold_cost_per_hour
from bg.ledger.estimator import EstimatorParams

SPACE = Path(__file__).with_name("param_space.yaml")


def default_knobs() -> Knobs:
    sp = yaml.safe_load(SPACE.read_text(encoding="utf-8"))
    return Knobs(**{k: v["default"] for k, v in sp["knobs"].items()})


def slots_to_full(soc: float, full: float, c_rate: float, slot_min: float) -> int:
    return max(1, math.ceil(max(full - soc, 0.0) / 100.0 / c_rate * 60.0 / slot_min))


def demand_slots(paths: np.ndarray, start_min: float, T: int, slot_min: float) -> np.ndarray:
    """Hourly integer paths (K, H) -> integer demand per slot (K, T), starting part-way
    into the current hour; each hour's count is spread over its slots, remainder first."""
    per = int(round(60 / slot_min))
    K, H = paths.shape
    out = np.zeros((K, H * per), dtype=int)
    for j in range(H):
        c = paths[:, j].astype(int)
        for q in range(per):
            out[:, j * per + q] = c // per + (q < c % per)
    skip = int(start_min // slot_min)
    out = out[:, skip:]
    if out.shape[1] < T:
        out = np.pad(out, ((0, 0), (0, T - out.shape[1])))
    return out[:, :T]


def prepare_log_paths(log_dir: str | Path, run_id: str | None) -> tuple[Path, Path]:
    """Validate an unused MPC log folder before creating or writing any file."""
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("run_id must be a non-empty string when log_dir is set")
    out = Path(log_dir)
    knobs_file, log_file = out / "knobs.json", out / "mpc_decisions.jsonl"
    if knobs_file.exists() or log_file.exists():
        raise FileExistsError(f"MPC log already exists in {out}; use a fresh folder per run")
    return knobs_file, log_file


class MPCPlanner:
    def __init__(
        self,
        params: Any,
        knobs: Knobs | None = None,
        costs: Costs | None = None,
        log_dir: str | Path | None = None,
        run_id: str | None = None,
    ):
        self.k = knobs or default_knobs()
        self.ep = EstimatorParams.from_params(params)
        self.costs = costs or Costs(pack_rupees=float(params("ledger.money.pack_cost_rupees")))
        self.full = float(params("charging.full_soc_pct"))
        self.c_rate = float(params("charging.default_c_rate"))
        self.ret_soc = float(params("drivers.swap_threshold_soc_mean"))
        self.solve_s: list[float] = []  # one entry per station solve
        self.fails = 0
        self.run_id = run_id
        self._log_file: Path | None = None
        if log_dir is not None:
            knobs_file, log_file = prepare_log_paths(log_dir, run_id)
            knobs_file.parent.mkdir(parents=True, exist_ok=True)
            knobs_file.write_text(json.dumps(asdict(self.k), indent=2), encoding="utf-8")
            self._log_file = log_file

    def _log_decision(
        self,
        st: StationState,
        D: np.ndarray,
        rush: np.ndarray,
        hold: float,
        start: list[int] | None,
        solve_s: float,
    ) -> None:
        if self._log_file is None:
            return
        row = {
            "run_id": self.run_id,
            "stock": asdict(st),
            "demand": D.tolist(),
            "rush": rush.tolist(),
            "hold_rupees_per_pack_slot": float(hold),
            "start": start,
            "fallback": start is None,
            "solve_s": float(solve_s),
        }
        with self._log_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, allow_nan=False) + "\n")

    def rush_slots(self, fc: StationForecaster, s: int, loc_h: float, T: int) -> np.ndarray:
        """Rush window (fix-1 rule on Guardian's own swap history) as a slot mask."""
        if not self.k.rush_lock or not fc.hist:
            return np.zeros(T, dtype=bool)
        m = np.mean(np.stack(fc.hist), axis=0)[s]
        act = m > 0
        base = m[act].mean() if act.any() else 0.0
        rush_h = act & (m >= 1.5 * base)
        hrs = (loc_h + np.arange(T) * self.k.slot_min / 60.0).astype(int) % 24
        return rush_h[hrs]

    def state(self, world: Any, s: int) -> StationState:
        inv, soc, k = world.inventory, world.soc, self.k
        full_now = sum(1 for b in inv.ready[s] if soc[b] >= self.full)
        fin = [
            slots_to_full(float(soc[b]), self.full, self.c_rate, k.slot_min)
            for b in inv.charging[s]
        ]
        wait = [int(b) for b in inv.waiting[s]]
        return StationState(
            chargers=int(world.stations.n_chargers[s]),
            full_now=full_now,
            finishing=fin,
            waiting_slots=[
                slots_to_full(float(soc[b]), self.full, self.c_rate, k.slot_min) for b in wait
            ],
            waiting_ids=wait,
            return_slots=slots_to_full(self.ret_soc, self.full, self.c_rate, k.slot_min),
        )

    def plan_station(
        self, world: Any, now: datetime, fc: StationForecaster, s: int, amb: float
    ) -> list[int] | None:
        """Pack ids to put on charge now, or None if the solve failed (caller falls back)."""
        k = self.k
        st = self.state(world, s)
        if not st.waiting_ids:
            return []
        loc = float(world.local_hour(now))
        T = k.horizon_slots
        H = math.ceil(T * k.slot_min / 60.0) + 1
        seed = (int(now.timestamp()) // 60 * 1009 + s) % (2**31)
        paths = sample_demand_scenarios(fc, [s], int(loc), H, k.n_scenarios, seed)[0]
        D = demand_slots(paths, (loc % 1.0) * 60.0, T, k.slot_min)
        hold = hold_cost_per_hour(self.ep, amb, self.costs) * k.slot_min / 60.0
        rush = self.rush_slots(fc, s, loc, T)
        m, x = build(st, D, hold, rush, k)
        sol, dt = solve(m, k)
        self.solve_s.append(dt)
        if sol is None:
            self.fails += 1
            self._log_decision(st, D, rush, hold, None, dt)
            return None
        free = len(world.inventory.free_chargers[s])
        start = []
        for (d, t), v in x.items():  # packs of a class are interchangeable
            if t == 0:
                n = int(round(sol[v]))
                ids = [b for b, dd in zip(st.waiting_ids, st.waiting_slots, strict=True) if dd == d]
                start += ids[:n]
        picked = start[: max(free, 0)]
        self._log_decision(st, D, rush, hold, picked, dt)
        return picked

    def timing(self) -> dict:
        t = np.array(self.solve_s) if self.solve_s else np.zeros(1)
        return {
            "solves": len(self.solve_s),
            "fails": self.fails,
            "solve_s_median": float(np.median(t)),
            "solve_s_p90": float(np.quantile(t, 0.9)),
            "solve_s_max": float(t.max()),
            # review M1: a solve stopped by the wall-clock limit depends on machine load;
            # a run with 0 hits is reproducible
            "time_limit_hits": int((t >= 0.95 * self.k.time_limit_s).sum()) if self.solve_s else 0,
        }
