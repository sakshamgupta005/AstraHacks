"""Long-run learning world report (Session 8). Harness: compares Guardian's learning with
the hidden truth.

    python scripts/long_report.py data/sim_v2/long 60 61 [--tune]
Reads g<seed>/ (Guardian + nudges) and b<seed>/ (baseline) runs with --telemetry.
Price tracking is a replay of the logged offers through three belief variants:
individual only, grouped prior, grouped prior + recency.
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from bg.common.config import load_params  # noqa: E402
from bg.learn.belief import PriceBelief  # noqa: E402
from bg.learn.coins import CoinRates  # noqa: E402

P = load_params()


def replay(d: Path, grouped: bool, lam: float, sd_within: float):
    offers = [json.loads(x) for x in (d / "offers.jsonl").read_text().splitlines() if x]
    truth = np.load(d / "truth_price_daily.npy")  # (days, n)
    groups = np.load(d / "groups.npy")
    n_days, n = truth.shape
    r = CoinRates.from_params(P)
    b = PriceBelief(
        n,
        np.log(float(P("nudge.prior_rupees_per_min")) * r.redeem_per_rupee),
        float(P("nudge.prior_sd_log")),
        r.driver_rupees_per_coin,
        float(P("nudge.noise_rupees")),
    )
    by_day: dict[int, list] = {}
    for o in offers:
        by_day.setdefault(int(o["day"]), []).append(o)
    err_w, ll_w = {}, {}
    seen = np.zeros(n, dtype=bool)
    for day in range(n_days):
        for o in by_day.get(day, []):
            dv = int(o["driver"])
            p = min(max(b.p_yes(dv, o["coins"], o["minutes_est"]), 1e-4), 1 - 1e-4)
            y = 1.0 if o["accepted"] else 0.0
            ll_w.setdefault(day // 7, []).append(-(y * np.log(p) + (1 - y) * np.log(1 - p)))
            b.update(dv, o["coins"], o["minutes_est"], bool(o["accepted"]))
            seen[dv] = True
        b.forget(lam)
        if grouped:
            b.set_group_priors(groups, sd_within)
        if seen.any():
            post = b.post_all()
            c = np.cumsum(post, axis=1)
            med = b.theta[np.minimum((c < 0.5).sum(axis=1), len(b.theta) - 1)]
            e = np.abs(np.log(med / truth[day]))
            err_w.setdefault(day // 7, []).append((np.median(e[seen]), np.median(e)))
    weeks = sorted(err_w)
    return (
        np.array([np.mean([x[0] for x in err_w[w]]) for w in weeks]),  # drivers with answers
        np.array([np.mean([x[1] for x in err_w[w]]) for w in weeks]),  # all drivers
        np.array([np.mean(ll_w.get(w, [np.nan])) for w in weeks]),
        weeks,
    )


def monthly(g: Path, bdir: Path, start=date(2027, 2, 1)):
    G, B = np.load(g / "daily_counters.npy"), np.load(bdir / "daily_counters.npy")
    n = min(len(G), len(B))
    G, B = G[:n], B[:n]
    months = np.array([(start + timedelta(days=i)).strftime("%b") for i in range(n)])
    out = {}
    for m in dict.fromkeys(months):
        idx = np.nonzero(months == m)[0]
        a, z = idx[0], idx[-1]

        def delta(X, col, a=a, z=z):
            return X[z, col] - (X[a - 1, col] if a > 0 else 0.0)

        out[m] = {
            "days": len(idx),
            "wear_cut_pct": 100 * (1 - delta(G, 3) / delta(B, 3)),
            "partial_per_1k_b": 1000 * delta(B, 0) / max(delta(B, 2), 1),
            "partial_per_1k_g": 1000 * delta(G, 0) / max(delta(G, 2), 1),
            "stranded_b": delta(B, 1),
            "stranded_g": delta(G, 1),
        }
    return out


def main(root: Path, seeds: list[int], tune: bool) -> None:
    sdw, lam = float(P("nudge.group_sd_within")), float(P("nudge.forget_per_day"))
    if tune:
        print("| sd within group | forget per day | price error, last 6 weeks (answered) |")
        print("|---|---|---|")
        for s_ in (0.4, 0.6, 0.8):
            for l_ in (0.8, 0.9, 0.95, 1.0):
                e = np.mean([replay(root / f"g{s}", True, l_, s_)[0][-6:].mean() for s in seeds])
                print(f"| {s_} | {l_} | {e:.3f} |")
        return
    variants = {
        "individual only": (False, 1.0),
        "grouped": (True, 1.0),
        "grouped + recency": (True, lam),
    }
    res = {
        k: [replay(root / f"g{s}", g, l_, sdw) for s in seeds] for k, (g, l_) in variants.items()
    }
    fig, ax = plt.subplots(1, 3, figsize=(15, 4.2))
    for k, rs in res.items():
        L = min(len(r[3]) for r in rs)
        ax[0].plot(range(1, L + 1), np.mean([r[0][:L] for r in rs], 0), lw=2, label=k)
        ax[1].plot(range(1, L + 1), np.mean([r[1][:L] for r in rs], 0), lw=2, label=k)
        ax[2].plot(range(1, L + 1), np.mean([r[2][:L] for r in rs], 0), lw=2, label=k)
    for a, t in zip(
        ax,
        (
            "Price error, drivers with answers",
            "Price error, all drivers",
            "Acceptance log loss (before each answer)",
        ),
        strict=True,
    ):
        a.set_title(t)
        a.set_xlabel("week")
        a.legend(fontsize=8)
    ax[0].set_ylabel("median |log(estimate / true price)|")
    fig.tight_layout()
    fig.savefig("docs/figures/long_learning.png", dpi=110)
    print("saved docs/figures/long_learning.png")
    for k, rs in res.items():
        L = min(len(r[3]) for r in rs)
        e = np.mean([r[0][:L] for r in rs], 0)
        a = np.mean([r[1][:L] for r in rs], 0)
        ll = np.mean([r[2][:L] for r in rs], 0)
        print(
            f"{k}: error (answered) wk1 {e[0]:.2f} -> wk{L} {e[-1]:.2f}; all drivers "
            f"{a[0]:.2f} -> {a[-1]:.2f}; log loss wk1 {ll[0]:.3f} -> last {np.nanmean(ll[-4:]):.3f}"
        )
    print(
        "\n| seed | offers | yes rate | coins per driver-day | broken promises (per week) | "
        "testing coins by week |"
    )
    print("|---|---|---|---|---|---|")
    for s in seeds:
        m = json.loads((root / f"g{s}" / "meta.json").read_text())
        nd = m["nudges"]
        br = [
            json.loads(x) for x in (root / f"g{s}" / "broken.jsonl").read_text().splitlines() if x
        ]
        wk = np.bincount([b["day"] // 7 for b in br], minlength=13) if br else np.zeros(13, int)
        tw = nd["testing_coins_by_week"]
        print(
            f"| {s} | {nd['offers']} | {nd['accepted'] / max(nd['offers'], 1):.2f} | "
            f"{nd['coins_issued'] / (m['drivers'] * m['days']):.2f} | {len(br)} "
            f"({', '.join(map(str, wk.tolist()))}) | "
            f"{', '.join(str(tw.get(str(w), 0)) for w in range(13))} |"
        )
        print(f"  sim: {nd['sim']}, best-time sent {nd['best_time_sent']}, kinds {nd['by_kind']}")
    print("\n| seed | month | days | wear cut | partial per 1k b / G | stranded b / G |")
    print("|---|---|---|---|---|---|")
    for s in seeds:
        for mo, v in monthly(root / f"g{s}", root / f"b{s}").items():
            print(
                f"| {s} | {mo} | {v['days']} | {v['wear_cut_pct']:.1f} % | "
                f"{v['partial_per_1k_b']:.1f} / {v['partial_per_1k_g']:.1f} | "
                f"{v['stranded_b']:.0f} / {v['stranded_g']:.0f} |"
            )


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if x != "--tune"]
    main(Path(a[0]), [int(x) for x in a[1:]], "--tune" in sys.argv)
