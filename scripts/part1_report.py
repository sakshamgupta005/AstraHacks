# ruff: noqa: E501
"""Session 9, Part 1 tables from scripts/part1_probe.py runs.

    uv run python scripts/part1_report.py nmin <dir>
    uv run python scripts/part1_report.py compare <dir> <label>=<base_prefix>:<guard_prefix> ...

Folders are <prefix>_<seed>. Terminal correction (Part 1.4, "restore" method): a run that
ends with fewer ready packs / less stored energy on shelves than the baseline is charged
the ageing of restoring the baseline's end state: cycling wear per kWh charged (from the
baseline run) x kWh short, plus the calendar wear of the charge ramp x ready packs short.
Signed, so a run that ends fuller gets credit. Electricity to restore at INR 9/kWh
(assumption, docs/sim_design.md). The oracle's shelf packs end at their return charge.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

INR_KWH = 9.0


def load(d: Path) -> dict:
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def seeds_of(root: Path, prefix: str) -> dict[int, dict]:
    out = {}
    for d in sorted(root.glob(f"{prefix}_*")):
        if (d / "meta.json").exists():
            out[int(d.name.rsplit("_", 1)[1])] = load(d)
    return out


def nmin(root: Path) -> None:
    rows: dict[int, list] = {}
    for d in sorted(root.glob("b_*_*")):
        if not (d / "meta.json").exists():
            continue
        m = load(d)
        p = m["probe"]
        sf = p["station_fail"]
        worst = max([v[1] / v[0] for v in sf.values() if v[0] >= 100] or [0.0])
        rows.setdefault(p["packs"], []).append(
            (m["seed"], p["fail_rate"], worst, p["visits_per_station_day"], p["packs_on_vehicles"])
        )
    print(
        "| total packs | x on-vehicle | seeds | failed visits (mean, max seed) | worst station (max) | visits/station-day | pass |"
    )
    print("|---|---|---|---|---|---|---|")
    for n in sorted(rows):
        r = np.array([x[1:] for x in rows[n]])
        ok = bool((r[:, 0] <= 0.01).all() and (r[:, 1] <= 0.03).all())
        print(
            f"| {n} | {n / r[0, 3]:.2f} | {len(r)} | {100 * r[:, 0].mean():.2f} % ({100 * r[:, 0].max():.2f} %) "
            f"| {100 * r[:, 1].max():.1f} % | {r[:, 2].mean():.1f} | {'yes' if ok else 'no'} |"
        )


def corr(b: dict, x: dict, e_x: float, n_x: float) -> float:
    pb = b["probe"]
    cyc_kwh = pb["cyc"] / max(pb["kwh_charged"], 1e-9)
    ramp = pb["floor_detail"]["ramp_per_handout"]
    e_v = 0.0  # review T3: charge left on vehicles too (Session 11 metas)
    if "end_kwh_vehicle" in pb and "end_kwh_vehicle" in x["probe"]:
        e_v = pb["end_kwh_vehicle"] - x["probe"]["end_kwh_vehicle"]
    return (pb["end_kwh_shelf"] - e_x + e_v) * cyc_kwh + (pb["end_ready"] - n_x) * ramp


def compare(root: Path, specs: list[str]) -> None:
    hdr = (
        "| world | seeds | wear cut raw | terminal-corrected | ceiling physical (corr.) | "
        "ceiling operational (corr.) | share of operational | end ready b / G | end kWh b / G | "
        "restore INR / run | failed visits b / G | partial per 1k pairs b / G | stranded b / G |"
    )
    print(hdr)
    print("|" + "---|" * (hdr.count("|") - 1))
    hist: dict[str, np.ndarray] = {}
    brk: dict[str, list] = {}
    for sp in specs:
        lab, pr = sp.split("=", 1)
        bp, gp = pr.split(":")
        B, G = seeds_of(root, bp), seeds_of(root, gp)
        ss = sorted(set(B) & set(G))
        if not ss:
            continue
        R = []
        for s in ss:
            b, g = B[s], G[s]
            pb, pg = b["probe"], g["probe"]
            wb, wg = b["truth_wear"], g["truth_wear"]
            wg_c = wg + corr(b, g, pg["end_kwh_shelf"], pg["end_ready"])
            fu = pb["floor_unlimited"] + corr(b, b, pb["end_kwh_shelf_oracle"], 0)
            fl = pb["floor_limited"] + corr(b, b, pb["end_kwh_shelf_oracle"], 0)
            R.append(
                [
                    1 - wg / wb,
                    1 - wg_c / wb,
                    1 - fu / wb,
                    1 - fl / wb,
                    pb["end_ready"],
                    pg["end_ready"],
                    pb["end_kwh_shelf"],
                    pg["end_kwh_shelf"],
                    (pb["end_kwh_shelf"] - pg["end_kwh_shelf"]) * INR_KWH,
                    pb["fail_rate"],
                    pg["fail_rate"],
                    b["partial_per_1k_pairs"],
                    g["partial_per_1k_pairs"],
                    b["stranded"],
                    g["stranded"],
                ]
            )
            hist.setdefault(lab + " baseline", np.zeros(5))
            hist.setdefault(lab + " Guardian", np.zeros(5))
            hist[lab + " baseline"] += pb["hist_soc_out"]
            hist[lab + " Guardian"] += pg["hist_soc_out"]
            c = pb["cal_lt50_50to90_90to98_ge98"]
            brk.setdefault(lab, []).append(
                [
                    c[2] + c[3],
                    c[0] + c[1],
                    pb["cyc"],
                    sum(c) - pb["cal_at_25c"],
                    wb,
                    pb["hi90_h_per_pack_day"],
                    pg["hi90_h_per_pack_day"],
                ]
            )
        r = np.array(R)
        m = r.mean(axis=0)
        sd = r.std(axis=0, ddof=1)  # review S4
        print(
            f"| {lab} | {len(ss)} | {100 * m[0]:.1f} ± {100 * sd[0]:.1f} % | {100 * m[1]:.1f} ± {100 * sd[1]:.1f} % "
            f"| {100 * m[2]:.1f} % | {100 * m[3]:.1f} % | {100 * m[1] / m[3]:.0f} % | {m[4]:.0f} / {m[5]:.0f} "
            f"| {m[6]:.0f} / {m[7]:.0f} | {m[8]:,.0f} | {100 * m[9]:.2f} / {100 * m[10]:.2f} % "
            f"| {m[11]:.1f} / {m[12]:.1f} | {m[13]:.0f} / {m[14]:.0f} |"
        )
    print("\nCharge handed over (evening packs excluded):\n")
    print("| run | <50 % | 50-70 % | 70-90 % | 90-98 % | >=98 % | total |")
    print("|---|---|---|---|---|---|---|")
    for k, h in hist.items():
        t = h.sum()
        cells = " | ".join(f"{int(x):,} ({100 * x / t:.2f} %)" for x in h)
        print(f"| {k} | {cells} | {int(t):,} |")
    print("\nBaseline wear breakdown (SoH points per run, mean over seeds):\n")
    print(
        "| world | calendar >= 90 % | calendar < 90 % | cycling | total | of calendar: above-25 C temperature effect | hours >= 90 % per pack-day b / G |"
    )
    print("|---|---|---|---|---|---|---|")
    for lab, v in brk.items():
        a = np.array(v).mean(axis=0)
        t = a[4]
        print(
            f"| {lab} | {a[0]:.1f} ({100 * a[0] / t:.1f} %) | {a[1]:.1f} ({100 * a[1] / t:.1f} %) "
            f"| {a[2]:.1f} ({100 * a[2] / t:.1f} %) | {t:.1f} | {a[3]:+.1f} ({100 * a[3] / t:+.1f} %) | {a[5]:.1f} / {a[6]:.1f} |"
        )


def chart(root: Path, out: Path, specs: list[str]) -> None:
    """Wear cut (terminal-corrected) and both ceilings vs the baseline's hours >= 90 %."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    pts = []
    for sp in specs:
        bp, gp = sp.split(":")
        B, G = seeds_of(root, bp), seeds_of(root, gp)
        r = []
        for s in sorted(set(B) & set(G)):
            b, g = B[s], G[s]
            pb, pg = b["probe"], g["probe"]
            wb = b["truth_wear"]
            wg = g["truth_wear"] + corr(b, g, pg["end_kwh_shelf"], pg["end_ready"])
            co = corr(b, b, pb["end_kwh_shelf_oracle"], 0)
            r.append(
                [
                    pb["hi90_h_per_pack_day"],
                    1 - wg / wb,
                    1 - (pb["floor_unlimited"] + co) / wb,
                    1 - (pb["floor_limited"] + co) / wb,
                ]
            )
        if r:
            pts.append(np.array(r).mean(axis=0))
    a = np.array(sorted(pts, key=lambda x: x[0]))
    fig, ax = plt.subplots(figsize=(7, 4.2))
    ax.plot(
        a[:, 0],
        100 * a[:, 2],
        "o--",
        color="#8a8a8a",
        label="physical upper bound (unlimited chargers)",
    )
    ax.plot(
        a[:, 0], 100 * a[:, 3], "s--", color="#3b6ea5", label="operational ceiling (real chargers)"
    )
    ax.plot(
        a[:, 0], 100 * a[:, 1], "o-", color="#c2571a", label="Guardian level 4 (terminal-corrected)"
    )
    ax.set_xlabel("Baseline: hours a pack sits at >= 90 % charge, per pack-day")
    ax.set_ylabel("Wear cut vs today's shops (%)")
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.3)
    ax.legend(frameon=False, fontsize=8)
    ax.set_title("Wear cut vs time packs sit full (N_min world, 21 d, development)", fontsize=10)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    for x in a:
        print(f"| {x[0]:.1f} | {100 * x[1]:.1f} % | {100 * x[2]:.1f} % | {100 * x[3]:.1f} % |")


if __name__ == "__main__":
    if sys.argv[1] == "chart":
        chart(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4:])
        sys.exit()
    cmd, root = sys.argv[1], Path(sys.argv[2])
    if cmd == "nmin":
        nmin(root)
    else:
        compare(root, sys.argv[3:])
