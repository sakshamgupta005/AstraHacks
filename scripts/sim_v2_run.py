"""Run Simulation v1 or v2 with a policy; truth wear + counters + bot measurements.

    python scripts/sim_v2_run.py --world v2 --city delhi --batteries 5000 --days 7 --seed 42 \
        --policy baseline --start 2027-02-01 --out data/sim_v2/b42

Writes meta.json, story.parquet (v2), visits.npz (v2). Same wear metric for v1 and v2
(sum of the ageing-truth increments), so the two worlds compare like for like.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from bg.common.config import load_params, load_sim_config, project_root
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.policies.scheduler import OvernightScheduler
from bg.sim.world import World


def run(
    world_kind: str,
    city: str,
    n: int,
    days: float,
    seed: int,
    policy: str,
    start: str,
    out: Path | None,
    story: bool = True,
    early_fix: bool = True,
    sets: list[str] | None = None,
    pack_2w: float | None = None,
) -> dict:
    cfg, params = load_sim_config(), load_params()
    for kv in sets or []:
        k, v = kv.split("=", 1)
        params.override(k, v)
    pol = BaselinePolicy(params) if policy == "baseline" else OvernightScheduler(params)
    t0 = datetime.fromisoformat(start).replace(tzinfo=UTC)
    if world_kind == "v2":
        from bg.sim.v2.world import WorldV2

        w = WorldV2(
            city,
            cfg,
            params,
            pol,
            t0,
            n,
            seed,
            story=story,
            early_start_fix=early_fix,
            pack_kwh_2w=pack_2w,
        )
    else:
        w = World(cfg, params, pol, t0, n, seed)
    tick = float(cfg["modes"]["fast_forward"]["tick_s"])
    steps = int(round(days * 86400 / tick))
    wear = 0.0
    wall = time.time()
    for _ in range(steps):
        w.step(tick)
        wear += float(w.last_wear.sum())
    c = w.counters
    meta = {
        "world": world_kind,
        "city": city if world_kind == "v2" else "v1-bbox",
        "batteries": n,
        "days": days,
        "seed": seed,
        "policy": policy,
        "start": start,
        "drivers": int(w.drivers.n),
        "stations": int(w.stations.n),
        "truth_wear": round(wear, 3),
        "swaps": c.swaps,
        "partial_swaps": c.partial_swaps,
        "stranded": c.stranded,
        "blocked_by_closure": c.blocked_by_closure,
        "offers_made": c.offers_made,
        "offers_accepted": c.offers_accepted,
        "wall_s": round(time.time() - wall, 1),
    }
    if world_kind == "v2":
        meta["v2"] = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in w.v2.items()}
        meta["shop_reports"] = len(w.shops.reports)
        meta["pair_visits"] = int(w.v2["packs_moved"] - w.v2["visits"])
        meta["partial_per_1k_pairs"] = round(
            1000 * c.partial_swaps / max(meta["pair_visits"], 1), 2
        )
        meta["partial_diag"] = w.partial_diag
        pv = np.array([v[4] for v in w.visit_log]) if w.visit_log else np.zeros(0)
        st_v = np.array([v[2] for v in w.visit_log], dtype=int) if w.visit_log else np.zeros(0, int)
        meta["pair_share_true"] = [
            round(float((pv[st_v == x] == 2).sum() * 2 / max(pv[st_v == x].sum(), 1)), 3)
            for x in range(w.stations.n)
        ]
        if policy == "scheduler":
            meta["pair_share_est"] = [round(pol.pair_share(x), 3) for x in range(w.stations.n)]
            meta["service_first_baseline_hours"] = len(pol.service_hours)
            meta["fallback_hours"] = len(pol.fallback_hours)
            meta["valve_switches_on"] = sum(1 for v in pol.valve_log if v["valve"] == "on")
            days_on: dict = {}
            for v in pol.valve_log:
                if v["valve"] == "on":
                    days_on[v["ts"][:10]] = days_on.get(v["ts"][:10], 0) + 1
            meta["valve_on_per_day"] = days_on
        sh = np.array(w.stranded_hours)
        meta["stranded_0600_0830"] = int(((sh >= 6.0) & (sh < 8.5)).sum())
        if policy == "scheduler":
            meta["evening_notices"] = len(pol.notices)
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
        if world_kind == "v2":
            if w.story is not None:
                w.story.write(out / "story.parquet")
            d = w.drivers
            vl = np.array(w.visit_log, dtype=object)
            np.savez_compressed(
                out / "bots.npz",
                visits=np.array([v[:5] + (v[6],) for v in w.visit_log], dtype=float).reshape(-1, 6),
                reasons=np.array([v[5] for v in w.visit_log] if len(vl) else [], dtype=str),
                day_km=np.array(w.day_km + [w.km_today]),
                seg3=d.seg3,
                main_cor=d.corridor[:, 0],
                home=d.home,
                cor_weight=w.cor.weight,
                evening=np.array(w.evening, dtype=float).reshape(-1, 4),
                tz_s=w.tz.total_seconds(),
                start=t0.timestamp(),
            )
            (out / "answer_key.json").write_text(json.dumps(w.answer_key_v2()), encoding="utf-8")
    return meta


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world", choices=["v1", "v2"], default="v2")
    ap.add_argument("--city", default="delhi")
    ap.add_argument("--batteries", type=int, default=2000)
    ap.add_argument("--days", type=float, default=2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--policy", choices=["baseline", "scheduler"], default="baseline")
    ap.add_argument("--start", default="2027-02-01")
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-story", action="store_true")
    ap.add_argument("--no-early-fix", action="store_true", help="v2: drivers ignore opening hours")
    ap.add_argument("--set", action="append", default=[], help="param=value")
    ap.add_argument("--pack-2w", type=float, default=None, help="v2: 2W pack kWh")
    a = ap.parse_args()
    out = (
        Path(a.out)
        if a.out
        else project_root()
        / "data"
        / "sim_v2"
        / (f"{a.world}_{a.city}_{a.policy}_s{a.seed}_{a.batteries}x{a.days:g}")
    )
    m = run(
        a.world,
        a.city,
        a.batteries,
        a.days,
        a.seed,
        a.policy,
        a.start,
        out,
        not a.no_story,
        not a.no_early_fix,
        a.set,
        a.pack_2w,
    )
    print(json.dumps(m))


if __name__ == "__main__":
    main()
