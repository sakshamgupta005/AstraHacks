"""Run Simulation v1 or v2 with a policy; truth wear + counters + bot measurements.

    python scripts/sim_v2_run.py --world v2 --city delhi --batteries 5000 --days 7 --seed 42 \
        --policy baseline --start 2027-02-01 --out data/sim_v2/b42

Writes meta.json, story.parquet (v2), visits.npz (v2). Same wear metric for v1 and v2
(sum of the ageing-truth increments), so the two worlds compare like for like.
"""

from __future__ import annotations

import argparse
import copy
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from bg.common.config import load_params, load_sim_config, project_root
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.policies.scheduler import OvernightScheduler
from bg.sim.world import World, elapsed_s


def visit_stats(w) -> dict:
    """Visits per driver-day by segment (all driver-days, and days with at least one
    visit), the spread (share of driver-days with 0, 1, 2, 3, 4+ visits) and the hourly
    profile of visits (local time). From the world's visit log."""
    if not w.visit_log:
        return {}
    el = np.array([v[0] for v in w.visit_log], float)
    drv = np.array([v[1] for v in w.visit_log], int)
    h0 = w.local_hour(w.start_ts)
    loc = h0 + el / 3600.0
    day = (loc // 24).astype(int)
    n_days = int(day.max()) + 1
    cnt = np.zeros((w.drivers.n, n_days), int)
    np.add.at(cnt, (drv, day), 1)
    out = {
        "hourly_share": np.round(
            np.bincount((loc % 24).astype(int), minlength=24) / len(el), 4
        ).tolist()
    }
    why = np.array([v[5] for v in w.visit_log])
    hr = (loc % 24).astype(int)
    out["hourly_by_reason"] = {
        str(r): np.bincount(hr[why == r], minlength=24).tolist() for r in np.unique(why)
    }
    seg = w.drivers.seg3
    for name, m in (
        ("erickshaw", seg == 0),
        ("two_wheeler", seg != 0),
        ("delivery", seg == 1),
        ("ridehail", seg == 2),
    ):
        c = cnt[m]
        if c.size == 0:
            continue
        act = c[c > 0]
        out[name] = {
            "per_driver_day": round(float(c.mean()), 3),
            "per_active_day": round(float(act.mean()), 3) if act.size else 0.0,
            "share_0_1_2_3_4plus": [
                round(float((np.minimum(c, 4) == k).mean()), 3) for k in range(5)
            ],
        }
    return out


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
    nudges: str = "off",
    telemetry: bool = False,
    drivers: int | None = None,
    stations: int | None = None,
    world_version: str | None = None,
    crn: bool = False,
    restore_from: Path | None = None,
    handover: dict | None = None,
    save_at_day: float | None = None,
    save_to: Path | None = None,
) -> dict:
    """Session 12: `restore_from` starts from a saved world (bg.sim.snapshot) instead of day
    1; `handover` = {"sets": [...], "nudges": "learn"} switches it to a Guardian arm
    (bg.sim.branch); `save_at_day`/`save_to` save the world after that many days. A
    restored run's wear and floor cover only the days after the snapshot; world counters,
    visit logs and policy logs stay cumulative from day 1 (meta['restored'] = True)."""
    if restore_from is not None:
        return _run_restored(Path(restore_from), days, policy, handover, out, telemetry, story)
    # copies: both loaders are cached, and this run edits them (S12: no leak between runs)
    cfg, params = copy.deepcopy(load_sim_config()), copy.deepcopy(load_params())
    if world_version:
        cfg["world"]["version"] = world_version
    v4 = cfg["world"].get("version") == "v4"  # world v4 = v3 + calibration overlay
    if crn:
        cfg["world"]["crn"] = True
    if drivers:
        cfg["world"]["n_drivers"] = drivers
    if stations:
        cfg["world"]["n_stations"] = stations
    from bg.sim.v2.sources import registry, set_overrides

    src_sets: dict[str, float] = {}  # --set on a sources.yaml key (world behaviour knobs)
    for kv in sets or []:
        k, v = kv.split("=", 1)
        if k in registry():
            src_sets[k] = float(v)
        if k not in registry() or k == "stations.share_24h":  # the one key in both files
            params.override(k, v)
    if v4:
        import yaml

        from bg.common.config import project_root

        cal = yaml.safe_load(
            (project_root() / "config" / "calibration_v4.yaml").read_text(encoding="utf-8")
        )
        src_sets = {**{k: e["value"] for k, e in cal["sources"].items()}, **src_sets}
        set_keys = {kv.split("=", 1)[0] for kv in sets or []}
        for k, e in cal["params"].items():
            if k not in set_keys:  # an explicit --set wins over the v4 default
                params.override(k, str(e["value"]))
    set_overrides(src_sets)
    pol = BaselinePolicy(params) if policy == "baseline" else OvernightScheduler(params)
    t0 = datetime.fromisoformat(start).replace(tzinfo=UTC)
    if world_kind == "v2":
        from bg.sim.v2.world import WorldV2

        W = WorldV2
        if cfg["world"].get("version", "v2") in ("v3", "v4"):  # real sites, traffic, transit
            from bg.sim.v3.world import WorldV3 as W
        w = W(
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
    w._run_cfg = cfg  # Session 12: kept with the world for snapshots
    eng = None
    if nudges != "off":
        from bg.learn.nudge import NudgeEngine

        eng = NudgeEngine(params, nudges, seed)
        if policy == "scheduler":
            eng.planner = pol  # Guardian's own forecasts and arrivals
        if nudges == "perfect":  # the B5 ceiling reads the hidden price
            eng.truth_price = lambda d, kind: w._eff_price(d, kind)
        w.attach_nudger(eng)
    return _loop(
        w,
        pol,
        eng,
        cfg,
        params,
        world_kind,
        city,
        n,
        days,
        seed,
        policy,
        out,
        story,
        telemetry,
        fresh=True,
        save_at_day=save_at_day,
        save_to=save_to,
    )


def _run_restored(path, days, policy, handover, out, telemetry, story) -> dict:
    from bg.sim.snapshot import restore

    w, _ = restore(path)
    cfg, params = w._run_cfg, w.p
    pol, eng = w.policy._p, getattr(w, "nudger_raw", None)
    if handover is not None:
        from bg.sim.branch import handover as hand

        pol, eng = hand(w, list(handover.get("sets", [])), handover.get("nudges", "off"))
        policy = "scheduler"
    return _loop(
        w,
        pol,
        eng,
        cfg,
        params,
        "v2",
        w.city if hasattr(w, "city") else "delhi",
        w.n,
        days,
        w.seed,
        policy,
        out,
        story,
        telemetry,
        fresh=False,
    )


def _loop(
    w,
    pol,
    eng,
    cfg,
    params,
    world_kind,
    city,
    n,
    days,
    seed,
    policy,
    out,
    story,
    telemetry,
    fresh,
    save_at_day=None,
    save_to=None,
) -> dict:
    tick = float(cfg["modes"]["fast_forward"]["tick_s"])
    steps = int(round(days * 86400 / tick))
    wear = 0.0
    wall = time.time()
    tel: dict[str, list] = {
        k: [] for k in ("bms", "fec", "soc", "temp", "true_soh", "day_wear", "daily")
    }
    acc_soc = np.zeros(w.n) if telemetry else None
    acc_t, n_acc, day_wear = np.zeros(w.n), 0, np.zeros(w.n)
    last_day, last_hour = w._ld(), int(w.local_hour(w.now))
    # Oracle floor (Session 8, evaluation only): wear if every pack on a shelf had waited at
    # its return charge and been charged at the last possible minute (unlimited chargers,
    # perfect knowledge of every arrival). Avoidable = calendar wear a shelf pack takes
    # above what it would take at its return charge.
    floor_on = world_kind == "v2"  # every run: its own oracle floor (Session A, step 1)
    excess = 0.0
    if floor_on:
        from bg.sim.aging_truth import calendar_rate
        from bg.sim.world import S_COOLING, S_SHELF

        ap = w.truth.ap
        typ = float(params("drivers.swap_threshold_soc_mean"))
        if fresh:  # a restored world already carries its return charges
            on_st = w.station >= 0
            w.ret_soc[on_st] = np.minimum(w.soc[on_st], typ)
    daily: list[dict] = []  # cumulative at each local midnight (whole run vs steady state)
    full_held, n_held = 0.0, 0
    hr_last = int(w.local_hour(w.now)) if world_kind == "v2" else -1
    dl_last = w._ld() if world_kind == "v2" else -1
    save_step = None if save_at_day is None else int(round(save_at_day * 86400 / tick))
    for i_step in range(steps):
        if i_step == save_step:
            from bg.sim.snapshot import snapshot

            snapshot(w, save_to)
        if floor_on:
            sq0 = np.sqrt(w.truth.tau)
        w.step(tick)
        wear += float(w.last_wear.sum())
        if floor_on:
            m = ((w.state == S_SHELF) | (w.state == S_COOLING)) & (w.station >= 0) & w.active
            if m.any():
                lo = np.minimum(w.ret_soc[m], w.soc[m])
                ex = calendar_rate(w.temp[m], w.soc[m], ap) - calendar_rate(w.temp[m], lo, ap)
                excess += 100.0 * float((ex * (np.sqrt(w.truth.tau[m]) - sq0[m])).sum())
        if world_kind == "v2":
            hh = int(w.local_hour(w.now))
            if hh != hr_last:  # hourly: full packs held on shelves, network-wide
                hr_last = hh
                fs = float(w.full_soc)
                full_held += sum(
                    1 for x in range(w.stations.n) for b in w.inventory.ready[x] if w.soc[b] >= fs
                )
                n_held += 1
            if w._ld() != dl_last:
                dl_last = w._ld()
                inv = w.inventory
                stock = np.array(
                    [
                        len(inv.ready[x]) + len(inv.charging[x]) + len(inv.waiting[x])
                        for x in range(w.stations.n)
                    ]
                )
                daily.append(
                    {
                        "el_d": round(elapsed_s(w) / 86400.0, 3),
                        "wear": round(float(wear), 3),
                        "floor": round(float(wear - excess), 3),
                        "stranded": int(w.counters.stranded),
                        "partial": int(w.counters.partial_swaps),
                        "pairs": int(w.v2["packs_moved"] - w.v2["visits"]),
                        "stock": stock.tolist(),
                    }
                )
        if telemetry:
            day_wear += w.last_wear
            h = int(w.local_hour(w.now))
            if h != last_hour:  # hourly telemetry sample (charge, temperature)
                last_hour = h
                acc_soc += w.soc
                acc_t += w.temp
                n_acc += 1
            if w._ld() != last_day:  # daily: BMS SoH (noisy), cycles; truth kept apart
                last_day = w._ld()
                idx = np.arange(w.n)
                tel["bms"].append(w.bms_soh(idx))
                tel["fec"].append(w.fec.copy())
                tel["soc"].append(acc_soc / max(n_acc, 1))
                tel["temp"].append(acc_t / max(n_acc, 1))
                tel["true_soh"].append(100.0 - w.truth.total_loss + w.mfg_soh_offset)
                tel["day_wear"].append(day_wear.copy())
                tel["daily"].append(  # cumulative service counters at each local midnight
                    (
                        w.counters.partial_swaps,
                        w.counters.stranded,
                        w.v2["packs_moved"] - w.v2["visits"],
                        float(wear),
                    )
                )
                acc_soc[:], acc_t[:], n_acc, day_wear[:] = 0.0, 0.0, 0, 0.0
    if save_step is not None and save_step >= steps:  # save at the end of the run
        from bg.sim.snapshot import snapshot

        snapshot(w, save_to)
    c = w.counters
    meta = {
        "world": world_kind,
        "restored": not fresh,
        "world_version": cfg["world"].get("version", "v2"),
        "crn": bool(cfg["world"].get("crn", False)),
        "city": city if world_kind == "v2" else "v1-bbox",
        "batteries": n,
        "days": days,
        "seed": seed,
        "policy": policy,
        "start": w.start_ts.date().isoformat(),
        "drivers": int(w.drivers.n),
        "stations": int(w.stations.n),
        "truth_wear": round(wear, 3),
        "floor_wear": round(wear - excess, 3) if floor_on else None,
        "swaps": c.swaps,
        "partial_swaps": c.partial_swaps,
        "stranded": c.stranded,
        "blocked_by_closure": c.blocked_by_closure,
        "offers_made": c.offers_made,
        "offers_accepted": c.offers_accepted,
        "wall_s": round(time.time() - wall, 1),
    }
    if world_kind == "v2":
        w.settle_holds()  # review T1
        meta["v2"] = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in w.v2.items()}
        meta["shop_reports"] = len(w.shops.reports)
        meta["pair_visits"] = int(w.v2["packs_moved"] - w.v2["visits"])
        # Review U1 (Session 11): partial pair visits per 1,000 pair visits (was: every
        # partial pack, singles included, over pair visits). Partial visits of any kind per
        # 1,000 visits alongside. Old metas keep the old definition.
        meta["partial_per_1k_pairs"] = round(
            1000 * w.v2.get("partial_pair_visits", 0) / max(meta["pair_visits"], 1), 2
        )
        meta["partial_per_1k_visits"] = round(
            1000 * w.v2.get("partial_visits", 0) / max(w.v2["visits"], 1), 2
        )
        meta["metric_defs"] = "s11"  # partial metrics per review U1
        meta["partial_diag"] = w.partial_diag
        meta["visits_by_driver"] = visit_stats(w)  # calibration v4: each driver's own day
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
        meta["ripples"] = w.ripple.summary()
        meta["daily"] = daily
        la, lo = w.stations.lat, w.stations.lon
        dk = np.hypot(la[:, None] - la[None], (lo[:, None] - lo[None]) * 0.877) * 111.0
        np.fill_diagonal(dk, np.inf)
        meta["station_nearest_km"] = [round(float(x), 2) for x in dk.min(axis=1)]
        meta["full_held_mean"] = round(full_held / max(n_held, 1), 1)
        meta["shop_visits_daily"] = [r.astype(int).tolist() for r in w.ripple.v_hist] + [
            w.ripple.v_today.astype(int).tolist()
        ]
        meta["late"] = w.late_stats | {"handoffs_by_day": w.handoff_days, "diag": w.broken_diag}
        meta["life"] = w.life_stats
        if policy == "scheduler":
            meta["planner"] = {
                k: v
                for k, v in pol.stats().items()
                if k in ("field_team_station_hours", "field_team_station_days", "shared_clusters")
            }
        meta["bookings_sim"] = w.book_stats
        cnt = np.bincount(st_v, minlength=w.stations.n).astype(float)
        cs = np.sort(cnt)
        n_ = cs.size
        meta["traffic_gini"] = round(
            float((2 * np.arange(1, n_ + 1) - n_ - 1) @ cs / (n_ * max(cs.sum(), 1))), 4
        )
        meta["floor_note"] = "oracle: shelf packs wait at return charge, charged at the last minute"
        sh = np.array(w.stranded_hours)
        meta["stranded_0600_0830"] = int(((sh >= 6.0) & (sh < 8.5)).sum())
        if policy == "scheduler":
            meta["evening_notices"] = len(pol.notices)
            meta["t1_moves"] = pol.t1_moves
            meta["t2_pauses"] = len(pol.t2_pauses)
            meta["t2_pause_min"] = round(pol.t2_pause_min, 1)
            meta["t2_pauses_per_station_day"] = round(len(pol.t2_pauses) / (w.stations.n * days), 3)
    if eng is not None:
        meta["nudges"] = eng.summary()
        meta["nudges"]["evening_packs"] = w.v2.get("evening_packs", 0)
        meta["nudges"]["redirects"] = w.v2.get("redirects", 0)
        meta["nudges"]["lookahead_kept"] = w.v2.get("lookahead_kept", 0)
        meta["nudges"]["sim"] = w.nudge_stats
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        if eng is not None:
            import csv

            (out / "offers.jsonl").write_text(
                "\n".join(json.dumps(o) for o in eng.log), encoding="utf-8"
            )
            if eng.daily:
                np.savez_compressed(
                    out / "belief_daily.npz",
                    **{k: np.array([x[k] for x in eng.daily]) for k in eng.daily[0]},
                )
            np.save(out / "truth_price.npy", w.true_price())  # evaluation only
            np.save(out / "truth_price_daily.npy", np.array(w.price_daily))
            np.save(out / "groups.npy", eng.group)
            (out / "broken.jsonl").write_text(
                "\n".join(json.dumps(b) for b in eng.broken), encoding="utf-8"
            )
            rows = eng.book.rows()
            if rows:
                keys = sorted({k for r in rows for k in r}, key=lambda k: (k != "driver", k))
                with (out / "spend_sheet.csv").open("w", newline="", encoding="utf-8") as f:
                    cw = csv.DictWriter(f, fieldnames=keys)
                    cw.writeheader()
                    cw.writerows(rows)
        if telemetry and tel["bms"]:
            np.savez_compressed(
                out / "obs_packs.npz",
                **{k: np.array(tel[k], dtype=np.float32) for k in ("bms", "fec", "soc", "temp")},
            )
            np.save(out / "daily_counters.npy", np.array(tel["daily"], dtype=float))
            np.savez_compressed(  # evaluation only
                out / "truth_packs.npz",
                true_soh=np.array(tel["true_soh"], dtype=np.float32),
                day_wear=np.array(tel["day_wear"], dtype=np.float32),
            )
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
                start=w.start_ts.timestamp(),
            )
            if policy == "scheduler" and pol.arrival_log:  # T1 evaluation (Guardian log)
                al = pol.arrival_log
                np.savez_compressed(
                    out / "arrivals.npz",
                    t=np.concatenate([np.full(len(x[1]), x[0]) for x in al]),
                    drv=np.concatenate([x[1] for x in al]),
                    habit_h=np.concatenate([x[2] for x in al]),
                    live_h=np.concatenate([x[3] for x in al]),
                )
            if w.day_mult_log:  # truth: busy / quiet days (evaluation only)
                np.save(out / "day_mult.npy", np.array(w.day_mult_log, dtype=np.float32))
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
    ap.add_argument("--nudges", choices=["off", "learn", "naive", "perfect"], default="off")
    ap.add_argument("--telemetry", action="store_true", help="daily pack telemetry export")
    ap.add_argument("--drivers", type=int, default=None, help="v2: fix the driver count")
    ap.add_argument("--stations", type=int, default=None, help="v2: fix the station count")
    ap.add_argument("--world-version", choices=["v2", "v3"], default=None, help="v2 world flavour")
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
        a.nudges,
        a.telemetry,
        a.drivers,
        a.stations,
        a.world_version,
    )
    print(json.dumps(m))


if __name__ == "__main__":
    main()
