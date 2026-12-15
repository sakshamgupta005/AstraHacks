"""Capacity advisor: "+N chargers" or "+M packs" per station, with the evidence.

    python scripts/capacity_advisor.py data/proof/seed1042_cap [--stations 21] [--publish]

Reads a scheduler proof run (capacity.npz, station_init.json, meta.json). For each station
it replays that station's own swap attempts (time, returned SoC; stranded attempts too)
through the scheduler's planner (bg.scheduler.core.plan_station, the code the simulator
and the API use) and the same charge model, at 60 s steps. Stock at a station is constant
(each swap is one pack in, one out), so the replay starts from the station's shelf at t0.

Then it searches the smallest +N chargers, and separately the smallest +M packs (added
full), that fix the service a driver sees: partial + stranded <= max(1, 0.5 % of
attempts) and p95 wait for a full pack <= 5 min. A station with no service problem gets
"no change". Planner fallback hours (charge-everything hours) are reported as
information only: they cost wear, not service, and are not a capacity signal.

Simplifications (stated in the output): the replay's demand forecast is the station's
average attempts per local hour over the run (an oracle habit, so slightly optimistic);
drivers who were stranded or got a partial pack do not come back sooner or go elsewhere.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import uuid
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bg.common.config import load_params  # noqa: E402
from bg.scheduler.core import SchedulerConfig, StationState, plan_station  # noqa: E402
from bg.sim import battery_physics as phys  # noqa: E402

STEP_S = 60.0
REFRESH_S = 600.0


def habit_profile(att: np.ndarray, days: float, tz_s: float, start_ts: float) -> np.ndarray:
    """Average attempts per local hour of day (24,)."""
    h = (((att[:, 0] + start_ts + tz_s) // 3600) % 24).astype(int)
    return np.bincount(h, minlength=24) / max(days, 1e-9)


def replay(
    att: np.ndarray,
    init_soc: list[float],
    n_chargers: int,
    habit: np.ndarray,
    duration_s: float,
    start_ts: float,
    tz_s: float,
    cfg: SchedulerConfig,
    params,
    extra_chargers: int = 0,
    extra_packs: int = 0,
    spare: int | None = None,
) -> dict:
    if spare is not None:
        cfg = dataclasses.replace(cfg, spare=spare)
    full = float(params("charging.full_soc_pct"))
    c_rate = float(params("charging.default_c_rate"))
    target = float(params("charging.baseline_target_soc_pct"))
    eff = float(params("charging.efficiency"))
    t_start, t_min = (
        float(params("charging.taper_start_soc")),
        float(params("charging.taper_min_fraction")),
    )
    gain = float(params("drivers.min_soc_gain_pct"))
    lookahead = int(params("scheduler.lookahead_h"))
    soc = np.array(list(init_soc) + [100.0] * extra_packs, dtype=float)
    charging = np.zeros(soc.size, dtype=bool)
    nch = n_chargers + extra_chargers
    order = np.argsort(att[:, 0])
    att = att[order]
    k = 0
    queue: list[tuple[float, int]] = []
    fallback_hours: set[int] = set()  # bound at hour >= 1: stock or chargers short
    fallback_now: set[int] = set()  # bound at hour 0: buffer below this hour's need
    partial = stranded = full_sw = 0
    waits: list[float] = []  # minutes until a full pack, for attempts that found none
    chg_s = 0.0
    next_plan = 0.0
    t = 0.0
    while t < duration_s:
        # charging
        if charging.any():
            idx = np.nonzero(charging)[0]
            rate = c_rate * 100.0 * eff * phys.taper_fraction(soc[idx], t_start, t_min)
            soc[idx] = np.minimum(soc[idx] + rate * STEP_S / 3600.0, target)
            chg_s += idx.size * STEP_S
            charging[idx[soc[idx] >= target - 1e-9]] = False
        # arrivals
        while k < len(att) and att[k, 0] <= t:
            soc_in = att[k, 2]
            k += 1
            avail = np.nonzero(soc >= full)[0]
            ready = [b for b in avail if not charging[b]] or list(avail)
            if ready:
                b = ready[0]
                full_sw += 1
            else:
                b = int(np.argmax(soc))
                busy = np.nonzero(charging)[0]
                h = min((cfg.hours_to_full(float(soc[i])) for i in busy), default=None)
                if h is None:  # nothing charging: the best pack would have to start now
                    h = cfg.hours_to_full(float(soc[b]))
                waits.append(60.0 * float(h))
                if soc[b] < soc_in + gain:
                    stranded += 1
                    continue
                partial += 1
            charging[b] = False
            soc[b] = soc_in  # the returned pack takes its place
        # plan
        if t >= next_plan:
            next_plan = t + REFRESH_S
            lh = (t + start_ts + tz_s) / 3600.0
            hods = (int(lh) + np.arange(lookahead)) % 24
            prof = habit[hods]
            ready_n = int(((soc >= full) & ~charging).sum())
            waiting = [(int(b), float(soc[b])) for b in np.nonzero((soc < full) & ~charging)[0]]
            st = StationState(
                start_ts + t, nch, ready_n, [float(s) for s in soc[charging]], waiting
            )
            plan = plan_station(st, prof, cfg)
            if plan.mode == "fallback":
                (fallback_now if plan.first_scarce_slot == 0 else fallback_hours).add(
                    int(t // 3600)
                )
            queue = list(plan.starts)
        free = nch - int(charging.sum())
        now_ts = start_ts + t
        while queue and free > 0 and queue[0][0] <= now_ts:
            _, b = queue.pop(0)
            if not charging[b] and soc[b] < full:
                charging[b] = True
                free -= 1
        t += STEP_S
    n = len(att)
    w_all = np.r_[np.zeros(max(n - len(waits), 0)), np.asarray(waits)]
    return {
        "wait_p95_min": round(float(np.percentile(w_all, 95)), 1) if n else 0.0,
        "wait_mean_min_when_no_full": round(float(np.mean(waits)), 1) if waits else 0.0,
        "attempts": n,
        "full_swaps": full_sw,
        "partial": partial,
        "stranded": stranded,
        "fallback_hours": len(fallback_hours),
        "fallback_hours_bound_now": len(fallback_now),
        "charger_utilisation": round(chg_s / max(nch * duration_s, 1e-9), 3),
    }


WAIT_P95_MAX_MIN = 5.0


def ok(r: dict) -> bool:
    """Service only: partial swaps, stranded drivers and waits. Planner fallback hours are
    reported for information and do not drive the advice."""
    return (
        r["partial"] + r["stranded"] <= max(1, 0.005 * r["attempts"])
        and r["wait_p95_min"] <= WAIT_P95_MAX_MIN
    )


def smallest(f, lo: int, hi: int) -> tuple[int | None, dict | None]:
    """Smallest x in [lo, hi] with ok(f(x)), by doubling then bisection (assumes more
    capacity never makes it worse)."""
    prev, x = lo - 1, lo
    res = f(x)
    while not ok(res):
        if x >= hi:
            return None, None
        prev, x = x, min(x * 2, hi)
        res = f(x)
    best, best_r = x, res
    a, b = prev + 1, x - 1
    while a <= b:
        mid = (a + b) // 2
        r = f(mid)
        if ok(r):
            best, best_r, b = mid, r, mid - 1
        else:
            a = mid + 1
    return best, best_r


def advise(run: Path, stations: list[int] | None, params) -> dict:
    cap = np.load(run / "capacity.npz")
    meta = json.loads((run / "meta.json").read_text())
    init = json.loads((run / "station_init.json").read_text())
    att_all = cap["attempts"]
    dur = float(cap["duration_s"])
    days = dur / 86400.0
    start_ts, tz_s = float(cap["start_ts"]), float(cap["tz_s"])
    cfg = SchedulerConfig.from_params(params)
    ps = meta.get("policy_stats", {})
    fb_sim = {int(k): v for k, v in ps.get("fallback_by_station", {}).items()}
    ids = [str(x) for x in cap["station_ids"]]
    out = []
    for s in stations if stations is not None else range(len(ids)):
        att = att_all[att_all[:, 1] == s]
        n_ch = int(cap["n_chargers"][s])
        habit = habit_profile(att, days, tz_s, start_ts)
        evidence = {
            "sim_attempts": int(len(att)),
            "sim_partial": int((att[:, 3] == 1).sum()),
            "sim_stranded": int((att[:, 3] == 2).sum()),
            "sim_fallback_station_hours": int(fb_sim.get(s, 0)),
            "sim_charger_utilisation": round(float(cap["chg_seconds"][s]) / (n_ch * dur), 3),
            "chargers": n_ch,
            "packs": len(init[s]),
            "peak_hour_attempts_per_day": round(float(habit.max()), 1),
        }

        def run_(dc, dp, sp=None, att=att, shelf=init[s], n_ch=n_ch, habit=habit) -> dict:
            return replay(att, shelf, n_ch, habit, dur, start_ts, tz_s, cfg, params, dc, dp, sp)

        base = run_(0, 0)
        rec: dict = {
            "station_index": s,
            "station_id": ids[s],
            "evidence": evidence,
            "replay_base": base,
        }
        if ok(base):
            rec["recommendation"] = "no change: no partial swaps, strandings or waits to fix"
            rec["add_chargers"] = rec["add_packs"] = 0
        else:
            n_add, r_n = smallest(lambda n: run_(n, 0), 1, 32)
            rec["add_chargers"], rec["with_chargers"] = n_add, r_n
            m_add, r_m = smallest(lambda m: run_(0, m), 2, 128)
            rec["add_packs"], rec["with_packs"] = m_add, r_m
            # zero-capex lever: a larger spare-pack floor in this station's plan
            sp, r_sp = smallest(lambda k: run_(0, 0, k), cfg.spare + 1, cfg.spare + 32)
            rec["spare_packs_setting"], rec["with_spare"] = sp, r_sp
            if n_add is None and m_add is None:  # neither alone: try both together
                for n in (4, 8, 16, 32):
                    m, r = smallest(lambda m, n=n: run_(n, m), 2, 128)
                    if m is not None:
                        rec["combined"] = {"add_chargers": n, "add_packs": m, "result": r}
                        break
            parts = []
            if n_add:
                parts.append(f"+{n_add} chargers")
            if m_add:
                parts.append(f"+{m_add} packs")
            if "combined" in rec:
                cb = rec["combined"]
                parts.append(
                    f"+{cb['add_chargers']} chargers and +{cb['add_packs']} packs together"
                )
            if sp is not None:
                parts.append(f"spare-pack floor {sp} (planner setting, no capex)")
            rec["recommendation"] = (
                " or ".join(parts)
                if parts
                else (
                    "capacity does not fix it (+32 chargers, +128 packs, spare floor "
                    "+32 tried): the shortfall is in the plan or the forecast"
                )
            )
        out.append(rec)
    return {
        "run": run.name,
        "method": (
            "replay each station's own swap attempts through bg.scheduler.core.plan_station "
            "at 60 s steps; smallest addition with partial + stranded <= max(1, 0.5 % of "
            "attempts) and p95 wait <= 5 min; fallback hours are information only. "
            "Forecast in the replay: average attempts per local "
            "hour over the run (oracle habit). Stranded/partial drivers do not change "
            "behaviour in the replay."
        ),
        "stations": out,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--stations", default=None, help="comma-separated station indices")
    ap.add_argument("--publish", action="store_true", help="write to the experiments table")
    a = ap.parse_args()
    params = load_params()
    st = [int(x) for x in a.stations.split(",")] if a.stations else None
    res = advise(Path(a.run), st, params)
    out = Path(a.run) / ("capacity_advice.json" if st is None else f"capacity_{a.stations}.json")
    out.write_text(json.dumps(res, indent=1))
    for r in res["stations"]:
        print(
            r["station_id"],
            r["recommendation"],
            json.dumps(r["evidence"]),
            json.dumps(r["replay_base"]),
        )
    if a.publish:
        import asyncio

        import asyncpg

        from bg.common.config import settings

        async def pub():
            c = await asyncpg.connect(settings().pg_dsn)
            await c.execute(
                "INSERT INTO experiments (experiment_id, name, payload) VALUES ($1, $2, $3)",
                f"cap-{uuid.uuid4().hex[:8]}",
                "capacity_advisor",
                json.dumps(res),
            )
            await c.close()

        asyncio.run(pub())


if __name__ == "__main__":
    main()
