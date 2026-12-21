"""Session 12 Part A: SCREENING runs from warm-up snapshots, tuned with Optuna Hyperband.

    uv run python scripts/screen.py run --study r1 --packs 10000 --seeds 43 44 45 \
        --k 7 --trials 60 --workers 6
    uv run python scripts/screen.py report --study r1

Screening only decides what is worth a full run: never a claim (acceptance log, S12 note 1).
Each trial = one set of Guardian knobs (config/tuning_space.yaml), charging and nudge knobs
together, nudges "learn" with habits. Per seed: restore the snapshot, hand over to the arm,
step one day at a time and report the objective; Hyperband (rungs of min_days x 3^i days)
stops the worst two thirds at each rung. Workers share one journal file, so the pruning is
asynchronous across processes (ASHA-style).

Objective per day, mean over seeds, vs the baseline from the same snapshot (Part 4):
    wear INR saved (terminal-corrected, mid pack price) - driver minutes x INR 2 - coins INR
Terminal correction: the gap in charge stored in the fleet, valued at the baseline's own
cycle wear per full charge over the same days (the ramp term is left out).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import optuna
import yaml

from bg.common.config import project_root
from bg.sim.branch import handover
from bg.sim.snapshot import restore

ROOT = Path("data/screening")
SPACE = yaml.safe_load((project_root() / "config" / "tuning_space.yaml").read_text("utf-8"))
SCR = SPACE["screening"]
FIXED = ["nudge.habits=1"]  # every arm: full nudges


def snap_path(packs: int, seed: int, k: float) -> Path:
    return Path("data/snapshots") / f"v4_n{packs}_s{seed}_k{k:g}.pkl"


def coin_inr() -> float:
    from bg.common.config import load_params
    from bg.learn.coins import CoinRates

    return CoinRates.from_params(load_params()).company_rupees_per_coin


class Branch:
    """One world continuing from a snapshot; totals since the hand-over."""

    def __init__(self, snap: Path, sets: list[str] | None):
        self.w, _ = restore(snap)
        self.eng = None
        if sets is not None:
            _, self.eng = handover(self.w, [*FIXED, *sets], nudges="learn")
        self.tick = float(self.w._run_cfg["modes"]["fast_forward"]["tick_s"])
        self.wear, self.days = 0.0, 0
        self.t0 = self._totals()

    def _totals(self) -> dict:
        w, v, c = self.w, self.w.v2, self.w.counters
        cell_ah = w.spec.capacity_ah / w.truth.ap.cells_parallel
        return {
            "cyc": float(w.truth.cyc_by_bucket.sum()),
            "fulls": float(w.truth.phi_ch.sum()) / cell_ah,
            "minutes": v["travel_min"] - v.get("held_return_min", 0.0) + v["queue_min"],
            "failed": int(c.stranded + c.partial_swaps),
            "visits": int(v["visits"]),
        }

    def day(self) -> dict:
        for _ in range(int(round(86400 / self.tick))):
            self.w.step(self.tick)
            self.wear += float(self.w.last_wear.sum())
        self.days += 1
        t = self._totals()
        out = {k: t[k] - self.t0[k] for k in t}
        out |= {"wear": self.wear, "days": self.days}
        out["stored"] = float((self.w.soc * self.w.active).sum() / 100.0)
        out["coins"] = int(sum(self.eng.coins_week.values())) if self.eng else 0
        return out


def baseline(study: str, packs: int, seed: int, k: float, days: int) -> list[dict]:
    """The baseline (level 0) from the same snapshot, day by day; cached per study."""
    f = ROOT / study / f"base_n{packs}_s{seed}_k{k:g}.json"
    if f.exists():
        rows = json.loads(f.read_text("utf-8"))
        if len(rows) >= days:
            return rows
    b = Branch(snap_path(packs, seed, k), None)
    rows = [b.day() for _ in range(days)]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rows), "utf-8")
    return rows


def objective_inr(b: dict, g: dict, ci: float) -> tuple[float, float]:
    """(objective INR per day, failed-visit share difference in points; screening proxy)."""
    cyc_per_full = b["cyc"] / max(b["fulls"], 1e-9)
    wg = g["wear"] + (b["stored"] - g["stored"]) * cyc_per_full
    saved = (b["wear"] - wg) * SCR["pack_price_rupees"] / SCR["eol_points"]
    j = saved - (g["minutes"] - b["minutes"]) * SCR["driver_rupees_per_min"] - g["coins"] * ci
    fb = b["failed"] / max(b["visits"], 1)
    fg = g["failed"] / max(g["visits"], 1)
    return j / g["days"], 100.0 * (fg - fb)


def suggest(trial: optuna.Trial) -> list[str]:
    sets = []
    for k, s in SPACE["knobs"].items():
        if s["kind"] == "bool":
            v = trial.suggest_categorical(k, [0, 1])
        elif s["kind"] == "int":
            v = trial.suggest_int(k, *s["range"])
        else:
            v = trial.suggest_float(k, *s["range"])
        sets.append(f"{k}={v}")
    return sets


def champion_params() -> dict:
    ch = yaml.safe_load((project_root() / "config" / "champion.yaml").read_text("utf-8"))
    from bg.common.config import load_params

    p, got = load_params(), dict(kv.split("=", 1) for kv in ch["sets"])
    out = {}
    for k, s in SPACE["knobs"].items():
        raw = got.get(k, p(k))
        kind = s["kind"]
        out[k] = int(float(raw)) if kind in ("int", "bool") else float(raw)
    return out


def storage(study: str):
    from optuna.storages import JournalStorage
    from optuna.storages.journal import JournalFileBackend, JournalFileOpenLock

    (ROOT / study).mkdir(parents=True, exist_ok=True)
    f = str(ROOT / study / "journal.log")
    return JournalStorage(JournalFileBackend(f, lock_obj=JournalFileOpenLock(f)))  # Windows-safe


def make_study(study: str, worker_id: int = 0) -> optuna.Study:
    pr = optuna.pruners.HyperbandPruner(
        min_resource=SCR["min_days"],
        max_resource=SCR["max_days"],
        reduction_factor=SCR["reduction_factor"],
    )
    return optuna.create_study(
        study_name=study,
        storage=storage(study),
        direction="maximize",
        pruner=pr,
        sampler=optuna.samplers.TPESampler(seed=12 + worker_id),  # distinct per worker
        load_if_exists=True,
    )


def worker(a) -> None:
    st = make_study(a.study, a.worker_id)
    ci = coin_inr()
    base = {s: baseline(a.study, a.packs, s, a.k, SCR["max_days"]) for s in a.seeds}

    def obj(trial: optuna.Trial) -> float:
        sets = suggest(trial)
        trial.set_user_attr("sets", sets)
        trial.set_user_attr("label", "SCREENING (not a claim)")
        br = {s: Branch(snap_path(a.packs, s, a.k), sets) for s in a.seeds}
        val = float("nan")
        for d in range(1, SCR["max_days"] + 1):
            per = [objective_inr(base[s][d - 1], br[s].day(), ci) for s in a.seeds]
            val = float(np.mean([j for j, _ in per]))
            trial.set_user_attr("d_failed_pp", float(np.mean([f for _, f in per])))
            trial.set_user_attr("days", d)
            trial.report(val, d)
            if trial.should_prune():
                raise optuna.TrialPruned()
        return val

    st.optimize(obj, n_trials=a.trials)


def run(a) -> None:
    st = make_study(a.study)
    if not st.trials:  # the champion is screened under the same conditions
        st.enqueue_trial(champion_params(), user_attrs={"champion": True})
    if a.workers <= 1:
        worker(a)
        return
    per = -(-a.trials // a.workers)
    cmd = [sys.executable, __file__, "worker", "--study", a.study, "--packs", str(a.packs)]
    cmd += ["--k", str(a.k), "--trials", str(per), "--seeds", *map(str, a.seeds)]
    cmd += ["--min-days", str(SCR["min_days"]), "--max-days", str(SCR["max_days"])]
    for s in a.seeds:  # baselines once, before the workers race for them
        baseline(a.study, a.packs, s, a.k, SCR["max_days"])
    procs = [subprocess.Popen([*cmd, "--worker-id", str(i)]) for i in range(a.workers)]
    for p in procs:
        p.wait()


def report(a) -> None:
    st = make_study(a.study)
    done = [t for t in st.trials if t.state == optuna.trial.TrialState.COMPLETE]
    done.sort(key=lambda t: -t.value)
    print(f"SCREENING, study {a.study}: {len(done)} complete of {len(st.trials)} (not a claim)")
    for t in done[: a.top]:
        tag = " (champion)" if t.user_attrs.get("champion") else ""
        dfp = t.user_attrs["d_failed_pp"]
        print(f"#{t.number}{tag} INR/day {t.value:+.0f}  d failed {dfp:+.3f} pt")
        print("   ", " ".join(t.user_attrs["sets"]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "worker", "report"])
    ap.add_argument("--study", required=True)
    ap.add_argument("--packs", type=int)
    ap.add_argument("--seeds", type=int, nargs="+", default=[43, 44, 45])
    ap.add_argument("--k", type=float, default=7)
    ap.add_argument("--trials", type=int, default=30)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--worker-id", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--min-days", type=int, help="override (smoke tests)")
    ap.add_argument("--max-days", type=int, help="override (smoke tests)")
    a = ap.parse_args()
    for k in ("min_days", "max_days"):
        if getattr(a, k):
            SCR[k] = getattr(a, k)
    {"run": run, "worker": worker, "report": report}[a.cmd](a)


if __name__ == "__main__":
    main()
