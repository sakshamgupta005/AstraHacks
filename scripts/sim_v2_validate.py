"""Realism validation of a Simulation v2 run: table (markdown) + PNGs.

python scripts/sim_v2_validate.py data/sim_v2/<run> docs/figures/sim_v2
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

SEG = ("e-rickshaw", "delivery 2W", "ride-hailing 2W")
COL = ("#2f6db5", "#d9822b", "#3a9a5b")


def main(run: Path, figs: Path) -> None:
    figs.mkdir(parents=True, exist_ok=True)
    meta = json.loads((run / "meta.json").read_text())
    z = np.load(run / "bots.npz")
    v, seg3, home = z["visits"], z["seg3"], z["home"]
    tz, t0 = float(z["tz_s"]), float(z["start"])
    days = meta["days"]
    n_d = seg3.size
    el, drv, st, soc_in, packs = v[:, 0], v[:, 1].astype(int), v[:, 2].astype(int), v[:, 3], v[:, 4]
    hour = ((t0 + el + tz) % 86400) / 3600.0
    day = ((t0 + el + tz) // 86400).astype(int)
    rows: list[tuple[str, str, str]] = []

    # 1 daily km per segment (working days: km > 5)
    dk = z["day_km"][:-1] if z["day_km"].shape[0] > days else z["day_km"]
    fig, ax = plt.subplots(figsize=(6, 3.4))
    for s in range(3):
        k = dk[:, seg3 == s].ravel()
        k = k[k > 5]
        if k.size:
            ax.hist(k, bins=30, alpha=0.6, color=COL[s], label=SEG[s])
            rows.append(
                (
                    f"daily km, {SEG[s]}",
                    f"median {np.median(k):.0f}, P10-P90 "
                    f"{np.percentile(k, 10):.0f}-{np.percentile(k, 90):.0f}",
                    {0: "37-123 (58 typical, 110 BSES)", 1: "90-100", 2: "~80"}[s],
                )
            )
    ax.set_xlabel("km per working day (incl. commute)")
    ax.legend(frameon=False)
    _save(fig, figs / "daily_km.png")

    # 2 swaps per driver per day
    work_days = np.maximum((dk > 5).sum(axis=0), 1)
    per = np.bincount(drv, minlength=n_d) / work_days
    fig, ax = plt.subplots(figsize=(6, 3.4))
    for s in range(3):
        x = per[seg3 == s]
        ax.hist(x, bins=np.arange(0, 6.25, 0.25), alpha=0.6, color=COL[s], label=SEG[s])
        rows.append(
            (
                f"swap visits per driver-day, {SEG[s]}",
                f"mean {x.mean():.2f}",
                "2W riders 3-5 (thecore.in)" if s else "n/a (pairs)",
            )
        )
    ax.set_xlabel("swap visits per working day")
    ax.legend(frameon=False)
    _save(fig, figs / "swaps_per_driver_day.png")

    # 3 swap times of day
    fig, ax = plt.subplots(figsize=(6, 3.4))
    ax.hist(hour, bins=np.arange(0, 25), color=COL[0])
    ax.axvspan(11, 17, color="#999", alpha=0.15, label="preferred 11-17")
    ax.set_xlabel("local hour of swap visit")
    ax.legend(frameon=False)
    _save(fig, figs / "swap_hour.png")
    in_win = float(((hour >= 11) & (hour < 17)).mean())
    rows.append(("visits in 11:00-17:00", f"{100 * in_win:.0f} %", "86 % prefer (ScienceDirect)"))

    # 4 charge at swap
    fig, ax = plt.subplots(figsize=(6, 3.4))
    for s in range(3):
        ax.hist(
            soc_in[seg3[drv] == s],
            bins=np.arange(0, 80, 2.5),
            alpha=0.6,
            color=COL[s],
            label=SEG[s],
        )
    ax.set_xlabel("pack charge at swap (%)")
    ax.legend(frameon=False)
    _save(fig, figs / "soc_at_swap.png")
    for s in range(3):
        x = soc_in[seg3[drv] == s]
        if x.size:
            rows.append(
                (
                    f"charge at swap, {SEG[s]}",
                    f"median {np.median(x):.0f} %",
                    "riders swap at partial charge" if s else "5-40 % thresholds (assumed)",
                )
            )

    # 5 corridor share skew
    cnt = np.sort(np.bincount(z["main_cor"]))[::-1]
    cnt = cnt[cnt > 0]
    top10 = cnt[: max(1, int(np.ceil(0.1 * cnt.size)))].sum() / cnt.sum()
    fig, ax = plt.subplots(figsize=(6, 3.4))
    ax.bar(np.arange(cnt.size), cnt, color=COL[0], width=1.0)
    ax.set_xlabel("corridors used, busiest first")
    ax.set_ylabel("drivers")
    _save(fig, figs / "corridor_skew.png")
    rows.append(
        (
            "corridor share skew",
            f"top 10 % of {cnt.size} corridors carry {100 * top10:.0f} % of drivers",
            "few busy, many quiet (assumed Zipf 0.7)",
        )
    )

    # 6 trust-driven switching
    m2 = meta["v2"]
    habit_share = (st == home[drv]).mean() if st.size else 0.0
    rows.append(("visits at the registered station", f"{100 * habit_share:.0f} %", "-"))
    rows.append(
        (
            "trust-driven switches",
            f"{m2['trust_switches']} "
            f"({100 * m2['trust_switches'] / max(m2['visits'], 1):.1f} % of visits)",
            "-",
        )
    )

    # 7 swaps vs packs moved per station per day
    n_s = meta["stations"]
    vd = np.zeros((n_s, int(day.max() - day.min() + 1) if day.size else 1))
    pd_ = np.zeros_like(vd)
    np.add.at(vd, (st, day - day.min()), 1)
    np.add.at(pd_, (st, day - day.min()), packs)
    full = vd[:, :-1] if vd.shape[1] > 1 else vd
    fullp = pd_[:, :-1] if pd_.shape[1] > 1 else pd_
    fig, ax = plt.subplots(figsize=(5, 4))
    ax.scatter(full.ravel(), fullp.ravel(), s=8, color=COL[0], alpha=0.6)
    ax.set_xlabel("swap visits per station-day")
    ax.set_ylabel("packs moved per station-day")
    _save(fig, figs / "visits_vs_packs.png")
    rows.append(
        (
            "visits / packs moved per station-day",
            f"median {np.median(full):.0f} / {np.median(fullp):.0f}",
            "~40 swaps/day (evreporter partner)",
        )
    )

    # 8 stranded vs ran out
    fig, ax = plt.subplots(figsize=(5, 3.2))
    vals = [m2["stranded_station"], m2["ran_out_road"], m2["blocked_no_open"]]
    ax.bar(
        ["stranded at station", "ran out on road", "shift ended: none open"],
        vals,
        color=[COL[1], "#b33", "#777"],
    )
    for i, x in enumerate(vals):
        ax.text(i, x, str(x), ha="center", va="bottom")
    _save(fig, figs / "stranded_vs_ranout.png")
    rows.append(
        (
            "stranded at station / ran out on road",
            f"{m2['stranded_station']} / {m2['ran_out_road']} "
            f"(per 1k visits: {1000 * m2['stranded_station'] / max(m2['visits'], 1):.1f} / "
            f"{1000 * m2['ran_out_road'] / max(m2['visits'], 1):.2f})",
            "-",
        )
    )

    # 9 evening pack (data only)
    ev = z["evening"]
    if ev.size:
        rows.append(
            (
                "evening pack: charge at parking / hours parked",
                f"median {np.median(ev[:, 2]):.0f} % / {np.median(ev[:, 3]):.1f} h",
                "data only",
            )
        )

    md = ["| measure | simulated | source / expectation |", "|---|---|---|"]
    md += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    (figs / "validation.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


def _save(fig, p: Path) -> None:
    for s in ("top", "right"):
        fig.axes[0].spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(p, dpi=120)
    plt.close(fig)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
