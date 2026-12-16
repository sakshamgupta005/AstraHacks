"""B1: forecasts vs baselines on held-out days (the last week of each run).

    python scripts/learn_b1.py data/sim_v2/partb 43 44 ... 52
Reads the exported operator data of each run (swap records, offers, pack telemetry).
Remaining life is scored against truth_packs.npz here, in the harness, never by Guardian.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from bg.common.config import load_params, load_sim_config
from bg.learn.forecasts import Visits, next_swap, offer_acceptance, remaining_life, station_demand
from bg.sim.policies.baseline import BaselinePolicy
from bg.sim.v2.world import WorldV2


def stations(seed: int):
    p = load_params()
    w = WorldV2(
        "delhi",
        load_sim_config(),
        p,
        BaselinePolicy(p),
        datetime(2027, 2, 1, tzinfo=UTC),
        5000,
        seed,
        story=False,
    )
    return w.stations.lat.copy(), w.stations.lon.copy(), w.stations.n


def one(d: Path, seed: int) -> dict:
    z = np.load(d / "bots.npz")
    vis = z["visits"]
    hod0 = ((float(z["start"]) + float(z["tz_s"])) / 3600.0) % 24
    lat, lon, n_st = stations(seed)
    days = int(json.loads((d / "meta.json").read_text())["days"])
    test_from = days - 7
    v = Visits(
        vis[:, 0] / 3600.0,
        vis[:, 1].astype(int),
        vis[:, 2].astype(int),
        vis[:, 3],
        vis[:, 4].astype(int),
        z["home"],
        n_st,
        hod0,
    )
    out = {
        "demand": station_demand(v, days, test_from),
        "next_swap": next_swap(v, test_from, lat, lon),
    }
    offers = [json.loads(x) for x in (d / "offers.jsonl").read_text().splitlines() if x]
    # offers stop when the coin budget runs out, so the held-out days are the days of the
    # last 30 % of offers (chronological split) rather than the last calendar week
    a_from = int(np.quantile([o["day"] for o in offers], 0.7)) if offers else test_from
    out["acceptance"] = offer_acceptance(offers, max(a_from, 1))
    out["acceptance"]["test_from_day"] = a_from
    o, t = np.load(d / "obs_packs.npz"), np.load(d / "truth_packs.npz")
    rl = remaining_life(o["bms"], o["fec"], o["soc"], o["temp"], test_from)
    ts = t["true_soh"]
    r_true = (ts[-8] - ts[-1]) / 7.0
    ok = r_true > 1e-6
    days_true = (ts[-1] - 80.0) / np.where(ok, r_true, 1.0)
    ok &= days_true < 365 * 30  # same cap as the forecasts
    out["life"] = {
        "model_mae_days": float(np.mean(np.abs(rl["days_model"][ok] - days_true[ok]))),
        "base_mae_days": float(np.mean(np.abs(rl["days_base"][ok] - days_true[ok]))),
        "model_mdape": float(np.median(np.abs(rl["days_model"][ok] / days_true[ok] - 1))),
        "base_mdape": float(np.median(np.abs(rl["days_base"][ok] / days_true[ok] - 1))),
        "true_days_median": float(np.median(days_true[ok])),
        "n": int(ok.sum()),
        "importance": rl["importance"],
    }
    return out


def main(root: Path, seeds: list[int]) -> None:
    res = {s: one(root / f"s{s}", s) for s in seeds}
    (root / "b1_results.json").write_text(json.dumps(res, indent=1, default=float))

    def get(r, path):
        for k in path:
            r = r[k]
        return float(r)

    def agg(path, rs=None):
        x = np.array([get(r, path) for r in (rs or list(res.values()))])
        return f"{x.mean():.3g} ({x.min():.3g}-{x.max():.3g})"

    def row(label, metric, pm, pb, low=True, decide=True, rs=None):
        rs = rs or list(res.values())
        used = ""
        if decide:
            x = np.array([get(r, pm) for r in rs])
            y = np.array([get(r, pb) for r in rs])
            used = "model" if ((x < y) if low else (x > y)).mean() >= 0.8 else "baseline"
        base = agg(pb, rs) if pb else "-"
        print(f"| {label} | {metric} | {agg(pm, rs)} | {base} | {used} |")

    print("| forecast | metric | model, mean (range over seeds) | baseline | used |")
    print("|---|---|---|---|---|")
    for t in ("pairs", "singles"):
        d = ("demand", t)
        row(f"station demand, {t}", "MAE per station-hour", (*d, "model_mae"), (*d, "base_mae"))
        row(
            "",
            "P90 coverage (target 0.90)",
            (*d, "model_p90_cov"),
            (*d, "base_p90_cov"),
            decide=False,
        )
    n = ("next_swap",)
    row("driver next swap", "top-1 hit", (*n, "top1"), (*n, "base_top1"), low=False)
    row("", "top-3 hit", (*n, "top3"), (*n, "base_top3"), decide=False)
    row("", "time error, min", (*n, "time_mae_min"), (*n, "base_time_mae_min"))
    row("", "P10-P90 window holds the swap", (*n, "window_cover_p10_p90"), None, decide=False)
    ac = [r for r in res.values() if "logloss" in r["acceptance"]]
    if ac:
        a_ = ("acceptance",)
        row("offer acceptance", "log loss", (*a_, "logloss"), (*a_, "base_logloss"), rs=ac)
        row("", "calibration error (ECE)", (*a_, "ece"), (*a_, "base_ece"), decide=False, rs=ac)
    lf = ("life",)
    row("pack remaining life", "MAE, days", (*lf, "model_mae_days"), (*lf, "base_mae_days"))
    row("", "median abs % error", (*lf, "model_mdape"), (*lf, "base_mdape"), decide=False)
    r0 = next(iter(res.values()))
    print("\nimportance (seed", seeds[0], "):")
    for k, v in (
        ("demand", r0["demand"]["importance"]),
        ("next station", r0["next_swap"]["importance_station"]),
        ("next time", r0["next_swap"]["importance_time"]),
        ("life", r0["life"]["importance"]),
    ):
        print(" ", k, v)
    if "coefficients" in r0["acceptance"]:
        print("  acceptance coefficients", r0["acceptance"]["coefficients"])
    print(
        "  offers per seed (train/test):",
        [(r["acceptance"].get("n_train"), r["acceptance"].get("n_test")) for r in res.values()],
    )
    print("  true days to 80 %, median:", agg(("life", "true_days_median")))


if __name__ == "__main__":
    main(Path(sys.argv[1]), [int(x) for x in sys.argv[2:]])
