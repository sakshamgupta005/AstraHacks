"""Day 2 proof run: simulate with planted bad actors, run the ledger on what it can observe.

    python scripts/proof_run.py --batteries 20000 --days 14 --seed 1042
    python scripts/proof_run.py --seed 1042 --policy scheduler --compliance 0.6 \
        --start 2026-12-01 --tag dec_advisory60
    python scripts/proof_run.py --batteries 5000 --days 7 --seed 1042 --policy scheduler \
        --no-ledger --set scheduler.spare_packs=4 --tag sens_spare4     (sensitivity sweeps)

Every run also logs a passive demand forecast (the same model the scheduler uses, fed only
with the swap log and vehicle SoC) against the swaps that happened: forecast.npz.

The simulator runs in-process. Each tick, the same BatteryTelemetry dicts the simulator
would publish to Kafka, plus the swap log, go through `LedgerEngine` (the code the DB
worker uses). The ledger never sees the simulator's arrays, its ageing truth, or the
planted answer key. Kafka/TimescaleDB are skipped only for speed (80M+ rows).

Writes data/proof/seed<S>/:
  accum.npz         ledger aggregates (per battery, driver-week, station-week, day) + truth
  answer_key.json   the planted bad drivers and shops (hidden from the ledger)
  meta.json         run parameters, timings, counters
Then run scripts/proof_eval.py on that directory.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from bg.common.config import coerce_override, load_params, load_sim_config, project_root
from bg.common.logging import kv, setup_logging
from bg.common.weather import Weather
from bg.forecast.model import FleetForecaster, ForecastParams
from bg.ledger.attribution import BUCKET_ROAD, R_DEEP, R_OVER, REASONS
from bg.ledger.engine import LedgerEngine, telemetry_columns
from bg.sim.drivers import SEGMENTS
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.policies.scheduler import OvernightScheduler
from bg.sim.world import STATE_TO_BUCKET, World, sim_start

log = logging.getLogger("bg.proof")
WEEK_S = 7 * 86400.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batteries", type=int, default=20000)
    ap.add_argument("--days", type=float, default=14)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--policy", choices=["baseline", "scheduler"], default="baseline")
    ap.add_argument("--compliance", type=float, default=None, help="scheduler: <1 = advisory")
    ap.add_argument("--start", default=None, help="UTC date, e.g. 2026-12-01 (season)")
    ap.add_argument("--no-ledger", action="store_true", help="truth + counters only (sweeps)")
    ap.add_argument("--set", action="append", default=[], help="param=value; sim:world.x=v")
    ap.add_argument("--tag", default=None, help="output dir suffix")
    ap.add_argument("--intent-adoption", type=float, default=0.0, help="loyalty: share of drivers")
    ap.add_argument("--intent-honour", type=float, default=None, help="loyalty: share kept")
    ap.add_argument("--offpeak-share", type=float, default=0.0, help="loyalty: willing to shift")
    a = ap.parse_args()
    setup_logging("INFO")

    cfg, params = load_sim_config(), load_params()
    overrides = {}
    for kv_ in a.set:
        k, v = kv_.split("=", 1)
        if k.startswith("sim:"):
            node = cfg
            *parents, last = k[4:].split(".")
            for part in parents:
                node = node[part]
            node[last] = coerce_override({"value": node[last]}, v)
        else:
            params.override(k, v)
        overrides[k] = float(v)
    bad = dict(cfg["bad_actors"], enabled=True)
    start = sim_start(cfg, "fast-forward")
    if a.start:
        start = datetime.fromisoformat(a.start).replace(tzinfo=start.tzinfo)
    if a.policy == "baseline":
        policy = BaselinePolicy(params)
    else:
        policy = OvernightScheduler(params, compliance=a.compliance)
    world = World(cfg, params, policy, start, a.batteries, a.seed, bad)
    inv0 = world.inventory  # each station's shelf at t0 (capacity advisor replays from it)
    station_init = [
        [float(world.soc[b]) for b in (*inv0.ready[s], *inv0.charging[s], *inv0.waiting[s])]
        for s in range(world.stations.n)
    ]
    if a.intent_adoption > 0 or a.offpeak_share > 0:
        from bg.loyalty.sim import LoyaltySim

        world.loyalty = LoyaltySim(
            world, params, a.intent_adoption, a.offpeak_share, a.intent_honour
        )
    if params("nudges.enabled"):
        from bg.loyalty.nudges import Nudges

        world.nudges = Nudges(world, params)
    ff = cfg["modes"]["fast_forward"]
    tick, interval = float(ff["tick_s"]), float(ff["report_interval_s"])
    suffix = a.tag if a.tag else ("" if a.policy == "baseline" else policy.name)
    out = Path(
        a.out or project_root() / "data" / "proof" / f"seed{a.seed}{'_' * bool(suffix)}{suffix}"
    )
    tz_s = float(cfg["world"]["timezone_offset_hours"]) * 3600.0
    out.mkdir(parents=True, exist_ok=True)

    # What the company knows: registry rows (ids, segment, zone, commissioning date).
    drivers = world.driver_rows()
    stations = world.station_rows()
    batteries = world.battery_rows()
    weather = Weather(params, cfg["world"]["timezone_offset_hours"])
    engine = LedgerEngine(
        params,
        weather.ambient_at,
        [r["battery_id"] for r in batteries],
        np.array([r["commissioned_at"].timestamp() for r in batteries]),
        {r["driver_id"]: r["segment"] for r in drivers},
        station_ids=[r["station_id"] for r in stations],
    )
    # Rental records: which pack each driver holds at the start.
    t_start = start.timestamp()
    engine.on_handouts(
        [world.battery_ids[b] for b in world.driver_batt],
        world.driver_ids,
        np.full(world.drivers.n, t_start),
    )
    cap_ah = (
        float(params("battery.nominal_kwh"))
        * 1000.0
        / float(params("ledger.reference.pack_nominal_v"))
    )

    n_b, n_d, n_s = world.n, world.drivers.n, world.stations.n
    n_w = int(np.ceil(a.days * 86400.0 / WEEK_S))
    n_days = int(np.ceil(a.days))
    nr = len(REASONS)
    acc = {
        "batt_total": np.zeros((n_b, 3)),
        "batt_unavoidable": np.zeros((n_b, 3)),
        "batt_parts": np.zeros((n_b, nr)),
        "drv_km": np.zeros((n_d, n_w)),
        "drv_avoid": np.zeros((n_d, n_w)),
        "drv_road_wear": np.zeros((n_d, n_w)),
        "drv_amb_km": np.zeros((n_d, n_w)),
        "drv_soh_km": np.zeros((n_d, n_w)),
        "stn_parts": np.zeros((n_s, n_w, nr)),
        "stn_total": np.zeros((n_s, n_w)),
        "stn_swaps": np.zeros((n_s, n_w)),
        "day_total": np.zeros(n_days),
        "unattributed_road_wear": np.zeros(1),
        # wear by local hour of day (evaluation of opening hours / overnight charging)
        "led_hour_bucket": np.zeros((24, 3)),
        "led_hour_parts": np.zeros((24, nr)),
        "truth_hour_bucket": np.zeros((24, 3)),
        "truth_hour_shelf_full": np.zeros(24),  # shelf wear while SoC >= full_soc_pct
    }
    full_soc = float(params("charging.full_soc_pct"))
    partial_by_hour, swaps_by_hour = np.zeros(24), np.zeros(24)

    # Passive forecast, logged for evaluation (sees the swap log and vehicle SoC only).
    fc = FleetForecaster(
        n_s,
        world.drivers.home,
        world.open_h,
        world.close_h,
        ForecastParams.from_params(params),
        world.nearest_24h,
    )
    horizon = float(params("scheduler.horizon_h"))
    drv_idx = {d: i for i, d in enumerate(world.driver_ids)}
    stn_idx = {x: i for i, x in enumerate(world.station_ids)}
    n_hours = int(np.ceil(a.days * 24))
    fc_log = {
        k: np.full((n_hours, n_s), np.nan)
        for k in [f"{x}_{h}" for x in ("p50", "p90", "naive", "habit", "live") for h in "1H"]
    }
    fc_open = np.zeros((n_hours, n_s), dtype=bool)
    actual = np.zeros((n_hours + int(horizon) + 1, n_s))
    next_obs = 0.0

    def local_day() -> int:
        return int((world.now.timestamp() + tz_s) // 86400)

    def add(ib) -> None:
        if ib.n == 0:
            return
        b, bk = ib.battery, ib.bucket
        np.add.at(acc["batt_total"], (b, bk), ib.total)
        np.add.at(acc["batt_unavoidable"], (b, bk), ib.unavoidable)
        np.add.at(acc["batt_parts"], b, ib.parts)
        hr = (((ib.t1 + tz_s) % 86400.0) // 3600.0).astype(int)
        np.add.at(acc["led_hour_bucket"], (hr, bk), ib.total)
        np.add.at(acc["led_hour_parts"], hr, ib.parts)
        day = np.minimum(((ib.t1 - t_start) // 86400).astype(int), n_days - 1)
        np.add.at(acc["day_total"], day, ib.total)
        wk = np.minimum(((ib.t1 - t_start) // WEEK_S).astype(int), n_w - 1)
        road = bk == BUCKET_ROAD
        d = ib.driver
        rd = road & (d >= 0)
        acc["unattributed_road_wear"] += ib.total[road & (d < 0)].sum()
        drv_av = ib.parts[:, R_DEEP] + ib.parts[:, R_OVER]
        np.add.at(acc["drv_km"], (d[rd], wk[rd]), ib.km[rd])
        np.add.at(acc["drv_avoid"], (d[rd], wk[rd]), drv_av[rd])
        np.add.at(acc["drv_road_wear"], (d[rd], wk[rd]), ib.total[rd])
        np.add.at(acc["drv_amb_km"], (d[rd], wk[rd]), ib.ambient_c[rd] * ib.km[rd])
        np.add.at(acc["drv_soh_km"], (d[rd], wk[rd]), ib.soh[rd] * ib.km[rd])
        s = ib.station
        st = s >= 0
        np.add.at(acc["stn_parts"], (s[st], wk[st]), ib.parts[st])
        np.add.at(acc["stn_total"], (s[st], wk[st]), ib.total[st])

    duration = a.days * 86400.0
    elapsed, wall0, last_log = 0.0, time.monotonic(), time.monotonic()
    n_tel = n_swaps = 0
    t_ledger = 0.0
    while elapsed < duration:
        prev = elapsed
        if elapsed >= next_obs:
            fc.observe(elapsed, world.soc[world.driver_batt])
            next_obs += 600.0
        hi = int(elapsed // 3600)
        if elapsed % 3600 < tick and hi < n_hours:  # top of the hour: forecast ahead
            fc.roll(local_day())
            hl = world.local_hour(world.now)
            vsoc = world.soc[world.driver_batt]
            fc_open[hi] = world.open_mask()
            for H, tag in ((1.0, "1"), (horizon, "H")):
                f = fc.predict(hl, H, vsoc)
                for k in ("p50", "p90", "naive", "habit", "live"):
                    fc_log[f"{k}_{tag}"][hi] = f[k]
        ev = world.step(tick)
        elapsed += tick
        for sw in ev.swaps:
            si_, di_ = stn_idx[sw["station_id"]], drv_idx[sw["driver_id"]]
            hl = world.local_hour(world.now)
            fc.on_swap(si_, di_, sw["soc_in"], hl, local_day())
            actual[int(prev // 3600), si_] += 1
            swaps_by_hour[int(hl) % 24] += 1
            partial_by_hour[int(hl) % 24] += sw["soc_out"] < full_soc
        h = int(world.local_hour(world.now)) % 24
        tb = STATE_TO_BUCKET[world.state]
        acc["truth_hour_bucket"][h] += np.bincount(tb, weights=world.last_wear, minlength=3)
        shelf_full = (tb == 2) & (world.soc >= full_soc)
        acc["truth_hour_shelf_full"][h] += world.last_wear[shelf_full].sum()
        if a.no_ledger:
            n_swaps += len(ev.swaps)
            continue
        due = world.due_for_report(prev, elapsed, interval)
        recs = world.telemetry(due)
        t0 = time.monotonic()
        if ev.swaps:
            engine.on_handouts(
                [s["battery_out_id"] for s in ev.swaps],
                [s["driver_id"] for s in ev.swaps],
                np.full(len(ev.swaps), world.now.timestamp()),
            )
            wk = min(int(elapsed // WEEK_S), n_w - 1)
            for s in ev.swaps:
                acc["stn_swaps"][engine.stations.index[s["station_id"]], wk] += 1
            n_swaps += len(ev.swaps)
        if recs:
            cols = telemetry_columns(engine, recs)
            add(engine.process(**cols, cap_ah=cap_ah))
            n_tel += len(recs)
        t_ledger += time.monotonic() - t0
        if time.monotonic() - last_log > 30:
            last_log = time.monotonic()
            log.info(
                "progress %s",
                kv(
                    sim_day=round(elapsed / 86400, 2),
                    telemetry=n_tel,
                    swaps=n_swaps,
                    wall_s=round(last_log - wall0),
                    ledger_s=round(t_ledger),
                ),
            )
    wall = time.monotonic() - wall0
    np.savez_compressed(
        out / "forecast.npz", **fc_log, open=fc_open, actual=actual, horizon_h=horizon
    )

    # Truth (evaluation only): wear accrued during the run, by bucket.
    truth = world.truth.cal_by_bucket + world.truth.cyc_by_bucket  # (3, n)
    seg_names = [s.value for s in SEGMENTS]
    zones = sorted({r["zone"] for r in stations})
    np.savez_compressed(
        out / "accum.npz",
        **acc,
        truth_by_bucket=truth.T,
        truth_soh_start=100.0 - world.truth.prior_cal - world.truth.prior_cyc,
        drv_segment=np.array([seg_names.index(r["segment"]) for r in drivers]),
        stn_zone=np.array([zones.index(r["zone"]) for r in stations]),
        zones=np.array(zones),
        stn_ids=np.array([r["station_id"] for r in stations]),
        drv_ids=np.array([r["driver_id"] for r in drivers]),
        # evaluation-only ground truth about behaviour (never given to the ledger)
        drv_threshold_soc=world.drivers.threshold_soc,
        drv_load_factor=world.drivers.load_factor,
        stn_shelf_offset_c=world.stations.shelf_offset_c,
    )
    (out / "answer_key.json").write_text(
        json.dumps(
            {
                "bad_drivers": [world.driver_ids[i] for i in world.answer_key["bad_drivers"]],
                "bad_stations": [world.station_ids[i] for i in world.answer_key["bad_stations"]],
            },
            indent=1,
        )
    )
    night = [
        h
        for h in range(24)
        if h >= int(params("stations.close_hour_local"))
        or h < int(params("stations.open_hour_local"))
    ]
    meta = {
        "seed": a.seed,
        "policy": a.policy if a.policy == "baseline" else policy.name,
        "compliance": getattr(policy, "compliance", None),
        "overrides": overrides,
        "no_ledger": a.no_ledger,
        "share_24h_stations": int(world.is24.sum()),
        "batteries": n_b,
        "drivers": n_d,
        "stations": n_s,
        "days": a.days,
        "start": start.isoformat(),
        "end": (start + timedelta(seconds=duration)).isoformat(),
        "tick_s": tick,
        "report_interval_s": interval,
        "telemetry_rows": n_tel,
        "swaps": n_swaps,
        "charge_sessions": world.counters.sessions,
        "partial_swaps": world.counters.partial_swaps,
        "drivers_at_zero_soc_end": int((world.soc[world.driver_batt] <= 0).sum()),
        "stranded": world.counters.stranded,
        "blocked_by_closure": world.counters.blocked_by_closure,
        "after_hours_24h_swaps": world.counters.after_hours_24h_swaps,
        # peak fleet charging load, days after the first (day 1 starts from the initial state)
        "peak_charging_packs": max(
            [v[0] for v in list(world.counters.peak_by_day.values())[1:]] or [0]
        ),
        "peak_charging_kw": round(
            max([v[1] for v in list(world.counters.peak_by_day.values())[1:]] or [0.0]), 1
        ),
        "partial_offer": {
            k: getattr(world.counters, k)
            for k in (
                "offers_made",
                "offers_accepted",
                "offers_declined_waited",
                "offers_declined_took_best",
                "commissioned",
                "retired",
                "offer_wait_min",
                "offer_prorata_sum",
                "calibration_blocked",
            )
        }
        | {"max_cycles_since_full": int(world.cycles_since_full.max())},
        "policy_stats": policy.stats() if hasattr(policy, "stats") else {},
        "loyalty": world.loyalty.stats(world, a.days) if world.loyalty is not None else {},
        "nudges": world.nudges.summary(world, a.days) if world.nudges is not None else {},
        "partial_by_local_hour": partial_by_hour.astype(int).tolist(),
        "swaps_by_local_hour": swaps_by_hour.astype(int).tolist(),
        "truth_total": round(float(truth.sum()), 3),
        "truth_by_bucket": [round(float(x), 3) for x in truth.sum(1)],
        "truth_overnight_shelf": round(float(acc["truth_hour_bucket"][night, 2].sum()), 3),
        "truth_overnight_shelf_full": round(float(acc["truth_hour_shelf_full"][night].sum()), 3),
        "gaps_skipped": engine.gaps_skipped,
        "wall_s": round(wall, 1),
        "ledger_s": round(t_ledger, 1),
        "ledger_rows_per_s": round(n_tel / max(t_ledger, 1e-9)),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    att = np.array(world.attempts, dtype=float).reshape(-1, 4)
    np.savez_compressed(
        out / "capacity.npz",
        attempts=att,
        chg_seconds=world.chg_seconds,
        n_chargers=world.stations.n_chargers,
        open_h=world.open_h,
        close_h=world.close_h,
        station_ids=np.array(world.station_ids),
        duration_s=duration,
        start_ts=start.timestamp(),
        tz_s=tz_s,
    )
    (out / "station_init.json").write_text(json.dumps(station_init))
    log.info("done %s", kv(**meta))


if __name__ == "__main__":
    main()
