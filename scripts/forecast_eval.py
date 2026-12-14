"""Evaluate the logged demand forecast of a proof run (forecast.npz) against actual swaps.

    python scripts/forecast_eval.py data/proof/seed1042            # report
    python scripts/forecast_eval.py data/proof/seed42_fit --fit    # fit weights (dev seed)

Windows: every station, every hour once the forecaster has a full day of history, where
the station is open at the window start. Two horizons: 1 h and `scheduler.horizon_h`.
- MAE of P50 vs "same hours yesterday" (naive) and vs habit only.
- P90 coverage: share of windows with actual swaps <= P90 (target 90 %).
--fit (run twice; the second pass gives phi for the new weights): grid search (MAE)
of actual on (live, habit) over 1 h windows (the live signal's horizon), then the
dispersion phi that gives 90 % P90 coverage at the scheduler horizon.
Prints the values for params.yaml.
"""

from __future__ import annotations

import argparse
import json
from itertools import product
from pathlib import Path

import numpy as np

from bg.common.config import load_params
from bg.forecast.model import Z90, ForecastParams


def windows(z, tag: str, horizon: int):
    n_hours = z["p50_1"].shape[0]
    act = z["actual"]
    rows = [hi for hi in range(24, n_hours - horizon + 1)]
    a = np.stack([act[hi : hi + horizon].sum(0) for hi in rows])
    m = z["open"][rows] & ~np.isnan(z[f"p50_{tag}"][rows])
    return {k: z[f"{k}_{tag}"][rows][m] for k in ("p50", "p90", "naive", "habit", "live")} | {
        "actual": a[m]
    }


def report(w) -> dict:
    a = w["actual"]
    mae = lambda x: float(np.abs(x - a).mean())  # noqa: E731
    return {
        "windows": int(a.size),
        "mean_actual": round(float(a.mean()), 3),
        "mae_forecast_p50": round(mae(w["p50"]), 3),
        "mae_naive_yesterday": round(mae(w["naive"]), 3),
        "mae_habit_only": round(mae(w["habit"]), 3),
        "mae_improvement_vs_naive_pct": round(100 * (1 - mae(w["p50"]) / mae(w["naive"])), 1),
        "p90_coverage": round(float((a <= w["p90"]).mean()), 3),
        "p90_mean_over_p50": round(float((w["p90"] - w["p50"]).mean()), 3),
    }


def fit(w, w_h, fp: ForecastParams) -> dict:
    a, x = w["actual"], np.c_[w["live"], w["habit"]]
    best = None
    for bl, bh in product(np.arange(0, 2.01, 0.05), np.arange(0, 2.01, 0.05)):
        e = float(np.abs(x @ [bl, bh] - a).mean())  # MAE, matches what we report
        if best is None or e < best[0]:
            best = (e, bl, bh)
    _, bl, bh = best
    # phi from the logged P50 at the scheduler horizon: valid once params.yaml holds the
    # fitted weights (fit twice: weights, then phi).
    a, p50 = w_h["actual"], w_h["p50"]
    lo, hi = 0.01, 50.0
    for _ in range(60):
        phi = (lo + hi) / 2
        cov = (a <= p50 + Z90 * np.sqrt(phi * p50 + fp.phi0)).mean()
        lo, hi = (phi, hi) if cov < 0.9 else (lo, phi)
    return {
        "b_live": round(float(bl), 2),
        "b_habit": round(float(bh), 2),
        "dispersion_phi": round(hi, 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--fit", action="store_true")
    a = ap.parse_args()
    d = Path(a.run_dir)
    z = np.load(d / "forecast.npz")
    H = int(z["horizon_h"])
    fp = ForecastParams.from_params(load_params())
    out = {
        "run": d.name,
        "horizon_1h": report(windows(z, "1", 1)),
        f"horizon_{H}h": report(windows(z, "H", H)),
    }
    if a.fit:
        out["fit_on_this_run"] = fit(windows(z, "1", 1), windows(z, "H", H), fp)
    (d / "forecast_eval.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
