# ruff: noqa: E501
"""Session 10 tables and figures from scripts/part1_probe.py runs (development seeds).

    uv run python scripts/s10_report.py guard <guardian_prefix> [--world 8000]
    uv run python scripts/s10_report.py sens | tornado | summer | surge | all

Runs live in data/sim_v2/p1/main (Session 9) and data/sim_v2/s10/* (Session 10). A run is
<root>/<prefix>_<seed>/meta.json. Terminal correction and ceilings: scripts/part1_report.py.

Money (every value an ASSUMPTION, low / mid / high):
- pack price INR 15,000 / 20,000 / 30,000 (mid = ledger.money.pack_cost_rupees), replaced
  at 80 % SoH, so one SoH point of one pack = price / 20;
- coins at the company's cost per coin (bg.learn.coins.CoinRates, params);
- a failed visit (no full pack or pair, or stranded) INR 30 / 60 / 120 (lost swap revenue
  plus goodwill); a partial pack handed out INR 10 / 20 / 40;
- terminal restore: inside the terminal-corrected wear (ageing to restore the baseline's
  end state). The electricity stock difference is EXCLUDED (one-off, not a saving).
- per month = per 21-day run x 30 / 21, for the simulated network (1,852 drivers).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).parent))
from part1_report import corr  # noqa: E402

ROOTS = [
    Path("data/sim_v2/p1/main"),
    Path("data/sim_v2/s10/a"),
    Path("data/sim_v2/s10/g1"),
    Path("data/sim_v2/s10/g2"),
    Path("data/sim_v2/s10/g3"),
    Path("data/sim_v2/s10/fr"),
]
SEEDS = list(range(43, 53))
PRICE = {"low": 15000.0, "mid": 20000.0, "high": 30000.0}
FAIL_INR = {"low": 30.0, "mid": 60.0, "high": 120.0}
PART_INR = {"low": 10.0, "mid": 20.0, "high": 40.0}
MONTH = 30.0 / 21.0
FOOT = "Electricity stock difference excluded (one-off, not a saving). Development seeds."


def coin_inr() -> float:
    from bg.common.config import load_params
    from bg.learn.coins import CoinRates

    return CoinRates.from_params(load_params()).company_rupees_per_coin


def find(prefix: str, seed: int, roots=None) -> dict | None:
    for r in roots or ROOTS:
        f = r / f"{prefix}_{seed}" / "meta.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
    return None


def pair(bp: str, gp: str, seeds=SEEDS, g_root=None, b_root=None) -> list[tuple[int, dict, dict]]:
    out = []
    for s in seeds:
        b = find(bp, s, [Path(b_root)] if b_root else None)
        g = find(gp, s, [Path(g_root)] if g_root else None)
        if b and g:
            out.append((s, b, g))
    return out


def row(b: dict, g: dict, ci: float) -> dict:
    pb, pg = b["probe"], g["probe"]
    wb = b["truth_wear"]
    wg = g["truth_wear"] + corr(b, g, pg["end_kwh_shelf"], pg["end_ready"])
    co = corr(b, b, pb["end_kwh_shelf_oracle"], 0)
    coins = g.get("nudges", {}).get("coins_paid", 0) * ci
    if "partial_visits" in pg and "partial_visits" in pb:  # review U2 (Session 11 metas)
        # a failed visit with a partial pack is charged once, as a partial visit; FAIL_INR
        # covers only visits that got no pack (strandings)
        d_part = pg["partial_visits"] - pb["partial_visits"]
        d_fail = pg["failed_visits"] - pb["failed_visits"] - d_part
    else:  # legacy metas: the Session 10 (double-charging) formula, superseded rows only
        d_fail = pg["failed_visits"] - pb["failed_visits"]
        d_part = g["partial_swaps"] - b["partial_swaps"]
    net = {}
    month = 30.0 / g.get("days", 21.0)  # review U4: scale by the run's own length
    for k in PRICE:
        saved = (wb - wg) * PRICE[k] / 20.0
        net[k] = month * (saved - coins - d_fail * FAIL_INR[k] - d_part * PART_INR[k])
    return {
        "cut": 1 - wg / wb,
        "cut_raw": 1 - g["truth_wear"] / wb,
        "ceil_op": 1 - (pb["floor_limited"] + co) / wb,
        "d_fail_pp": 100 * (pg["fail_rate"] - pb["fail_rate"]),
        "d_part1k": g["partial_per_1k_pairs"] - b["partial_per_1k_pairs"],
        "fail_b": 100 * pb["fail_rate"],
        "fail_g": 100 * pg["fail_rate"],
        "part_b": b["partial_per_1k_pairs"],
        "part_g": g["partial_per_1k_pairs"],
        "stockout_rel": pg["fail_rate"] / max(pb["fail_rate"], 1e-9),
        "coins_month": MONTH * coins,
        "net": net,
    }


def upper(x: np.ndarray) -> float:
    n = len(x)
    if n < 2:
        return float("nan")
    return float(x.mean() + stats.t.ppf(0.975, n - 1) * x.std(ddof=1) / np.sqrt(n))


def guard(gp: str, n: int = 8000, bp: str | None = None, label: str = "", g_root=None) -> dict:
    """LEGACY Session 10 guardrail (mean <= 0 or upper <= limit): only to reproduce old
    verdicts. A policy equal to baseline passes it ~25 % of the time. New verdicts come from
    the registered driver-minutes rule, `s11_report.dm_verdict`."""
    bp = bp or f"n{n}_b"
    ci = coin_inr()
    P = pair(bp, gp, g_root=g_root)
    res = {}
    print(f"\n### Guardrail: {label or gp} vs {bp} ({len(P)} seeds)\n")
    print(
        "| seeds | n | failed visits b / G (%) | d failed, mean [upper 95 %] (pp) | partial/1k b / G | d partial, mean [upper 95 %] | pass | wear cut (corr.) | share of op. ceiling |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    for lab, keep in (
        ("all 43-52", lambda s: True),
        ("without 45", lambda s: s != 45),
        ("without 48", lambda s: s != 48),
        ("without 45, 48", lambda s: s not in (45, 48)),
    ):
        R = [row(b, g, ci) for s, b, g in P if keep(s)]
        if not R:
            continue
        df = np.array([r["d_fail_pp"] for r in R])
        dp = np.array([r["d_part1k"] for r in R])
        uf, up = upper(df), upper(dp)
        ok = (df.mean() <= 0 or uf <= 0.05) and (dp.mean() <= 0 or up <= 0.5)
        cut = np.array([r["cut"] for r in R])
        ce = np.array([r["ceil_op"] for r in R])
        print(
            f"| {lab} | {len(R)} | {np.mean([r['fail_b'] for r in R]):.2f} / {np.mean([r['fail_g'] for r in R]):.2f} "
            f"| {df.mean():+.3f} [{uf:+.3f}] | {np.mean([r['part_b'] for r in R]):.1f} / {np.mean([r['part_g'] for r in R]):.1f} "
            f"| {dp.mean():+.2f} [{up:+.2f}] | {'PASS' if ok else 'fail'} | {100 * cut.mean():.1f} ± {100 * cut.std(ddof=1):.1f} % | {100 * cut.mean() / ce.mean():.0f} % |"
        )
        res[lab] = {"pass": ok, "cut": cut.mean(), "rows": R}
    waits(P)
    return res


def waits(P) -> None:
    """Service cost of waiting (all seeds): queue wait incl. any headroom hold (minutes)."""
    keys = ("wait_mean_min", "wait_p90_min", "wait_mean_peak_min", "wait_p90_peak_min")
    print(
        "\n| arm | mean wait | P90 wait | mean wait, peak | P90 wait, peak | holds / day | hold min, mean |"
    )
    print("|---|---|---|---|---|---|---|")
    for lab, i in (("baseline", 1), ("Guardian", 2)):
        rs = [x[i] for x in P]
        v = [np.mean([r["ripples"][k] for r in rs]) for k in keys]
        hl = [h for r in rs for h in r["v2"].get("headroom_list", [])]
        days = sum(r["days"] for r in rs)
        hm = f"{np.mean([h[1] for h in hl]):.1f}" if hl else "-"
        print(
            f"| {lab} | " + " | ".join(f"{x:.2f}" for x in v) + f" | {len(hl) / days:.1f} | {hm} |"
        )


def pcause(prefix: str, root: str, out: Path) -> None:
    """Diagnosis: at each partial handout, the fullest pack on a charger at that station."""
    import matplotlib.pyplot as plt

    rows = []
    for s in SEEDS:
        m = find(prefix, s, [Path(root)])
        if m:
            rows += m["v2"].get("partial_charger", [])
    if not rows:
        print("no partial_charger data")
        return
    none = sum(1 for r in rows if r[1] is None)
    mins = np.array([r[2] for r in rows if r[2] is not None])
    socs = np.array([r[1] for r in rows if r[1] is not None])
    edges = [0, 5, 15, 30, 60, 120, 1e9]
    labs = ["<=5", "5-15", "15-30", "30-60", "60-120", ">120"]
    cnt = np.histogram(mins, edges)[0]
    n = len(rows)
    print(
        f"\n{n} partial handouts ({prefix}, {root}); none on charge: {none} ({100 * none / n:.0f} %)"
    )
    print("| minutes until the fullest charging pack is full | count | share |")
    print("|---|---|---|")
    print(f"| nothing on charge | {none} | {100 * none / n:.0f} % |")
    for lb, c in zip(labs, cnt, strict=True):
        print(f"| {lb} | {c} | {100 * c / n:.0f} % |")
    print(
        f"fullest charging pack: median {np.median(socs):.0f} %, P10 {np.percentile(socs, 10):.0f} %"
    )
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ax.bar(["none"] + labs, [none, *cnt], color="#4a6fa5")
    ax.set_xlabel("minutes until the fullest pack on a charger is full")
    ax.set_ylabel("partial handouts")
    ax.set_title(f"At each partial handout: how far was a full pack? ({prefix}, seeds 43-52)")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    print(f"saved {out}")


def sens() -> None:
    knobs = [
        ("current (0.35 chargers/pack)", "d5000_b"),
        ("chargers/pack 0.5", "d5000_cpp050_b"),
        ("chargers/pack 0.7", "d5000_cpp070_b"),
        ("chargers/pack 1.0", "d5000_cpp100_b"),
        ("swaps per driver -25 %", "d5000_km075_b"),
        ("swaps per driver -50 %", "d5000_km050_b"),
        ("charge time -25 %", "d5000_fast_b"),
        ("demand spread evenly", "d5000_even_b"),
        ("nightly truck (10 % of shelf)", "d5000_truck_b"),
        ("J1: chargers/pack 0.7 + swaps -25 %", "d5000_J1_b"),
        ("J2: chargers/pack 0.5 + swaps -50 %", "d5000_J2_b"),
        ("J3: chargers/pack 0.7 + charge -25 % + swaps -25 %", "d5000_J3_b"),
    ]
    print("\n### 5,000 packs, baseline, one knob at a time (seeds 43-52, 21 d, development)\n")
    print(
        "| knob | seeds | failed visits % (mean, min-max) | partial per 1k pairs | P90 wait at peak (min) | visits/station-day | chargers |"
    )
    print("|---|---|---|---|---|---|---|")
    for lab, pre in knobs:
        roots = [Path("data/sim_v2/s10/j")] if "_J" in pre else None
        M = [m for s in SEEDS if (m := find(pre, s, roots))]
        if not M:
            print(f"| {lab} | 0 | | | | | |")
            continue
        f = np.array([100 * m["probe"]["fail_rate"] for m in M])
        print(
            f"| {lab} | {len(M)} | {f.mean():.1f} ({f.min():.1f}-{f.max():.1f}) | {np.mean([m['partial_per_1k_pairs'] for m in M]):.0f} "
            f"| {np.mean([m['ripples']['wait_p90_peak_min'] for m in M]):.1f} | {np.mean([m['probe']['visits_per_station_day'] for m in M]):.1f} "
            f"| {np.mean([m['probe']['chargers'] for m in M]):.0f} |"
        )


def tornado(out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ci = coin_inr()
    S3 = [43, 44, 45]
    center = [row(b, g, ci) for _, b, g in pair("n8000_b", "n8000_g", S3)]
    c_cut = np.mean([r["cut"] for r in center])
    c_net = np.mean([r["net"]["mid"] for r in center])
    items = [
        (
            "swaps per driver (-25 % / +25 %)",
            ("t_km075_b", "t_km075_g"),
            ("t_km125_b", "t_km125_g"),
        ),
        (
            "chargers per pack (0.25 / 0.5)",
            ("t_cpp025_b", "t_cpp025_g"),
            ("t_cpp050_b", "t_cpp050_g"),
        ),
        ("temperature (-5 C / +5 C)", ("t_tm5_b", "t_tm5_g"), ("t_tp5_b", "t_tp5_g")),
        ("hours at 90 %+ today (plug-in 6 h / 0 min)", ("r360_b", "r360_g"), ("r0_b", "r0_g")),
        ("nudge compliance (price x2 / x0.5)", ("n8000_b", "t_pr2_g"), ("n8000_b", "t_pr05_g")),
    ]
    rows = []
    for lab, lo, hi in items:
        vals = []
        for bp, gp in (lo, hi):
            R = [row(b, g, ci) for _, b, g in pair(bp, gp, S3)]
            vals.append(
                (np.mean([r["cut"] for r in R]), np.mean([r["net"]["mid"] for r in R]))
                if R
                else (np.nan, np.nan)
            )
        rows.append((lab, vals[0], vals[1]))
    # pack price moves only money (wear cut unchanged)
    rows.append(
        (
            "pack price (INR 15k / 30k)",
            (c_cut, c_net * 0 + np.mean([r["net"]["low"] for r in center])),
            (c_cut, np.mean([r["net"]["high"] for r in center])),
        )
    )
    print("\n### Tornado at N_min (seeds 43-45, level 4 full, development)\n")
    print(
        f"Centre: wear cut {100 * c_cut:.1f} %, net INR {c_net:,.0f} per month (mid prices). {FOOT}\n"
    )
    print(
        "| assumption | low: wear cut / net INR per month | high: wear cut / net INR per month | swing in wear cut (points) |"
    )
    print("|---|---|---|---|")
    for lab, lo, hi in rows:
        print(
            f"| {lab} | {100 * lo[0]:.1f} % / {lo[1]:,.0f} | {100 * hi[0]:.1f} % / {hi[1]:,.0f} | {100 * abs(hi[0] - lo[0]):.1f} |"
        )
    rows.sort(key=lambda r: abs(r[2][0] - r[1][0]))
    fig, axs = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True)
    y = np.arange(len(rows))
    for ax, k, cen, sc, xl in (
        (axs[0], 0, c_cut, 100, "wear cut (%)"),
        (axs[1], 1, c_net, 1e-3, "net INR per month, mid prices (thousand)"),
    ):
        for i, (_, lo, hi) in enumerate(rows):
            ax.barh(i, (lo[k] - cen) * sc, left=cen * sc, color="#3b6ea5", height=0.6)
            ax.barh(i, (hi[k] - cen) * sc, left=cen * sc, color="#c2571a", height=0.6)
        ax.axvline(cen * sc, color="k", lw=0.8)
        ax.set_xlabel(xl)
        ax.grid(axis="x", alpha=0.3)
    axs[0].set_yticks(y, [r[0] for r in rows], fontsize=8)
    axs[0].set_title("blue = first value, orange = second value", fontsize=8)
    fig.suptitle(
        "What moves Guardian's result? N_min world, level 4, seeds 43-45 (development)", fontsize=10
    )
    fig.tight_layout()
    fig.savefig(out, dpi=150)


def simple(lab: str, bp: str, gp: str, seeds=SEEDS) -> None:
    ci = coin_inr()
    R = [row(b, g, ci) for _, b, g in pair(bp, gp, seeds)]
    if not R:
        print(f"| {lab} | 0 |")
        return
    print(
        f"| {lab} | {len(R)} | {100 * np.mean([r['cut'] for r in R]):.1f} % | {100 * np.mean([r['ceil_op'] for r in R]):.1f} % "
        f"| {np.mean([r['fail_b'] for r in R]):.2f} / {np.mean([r['fail_g'] for r in R]):.2f} | {np.mean([r['part_b'] for r in R]):.1f} / {np.mean([r['part_g'] for r in R]):.1f} |"
    )


def head() -> None:
    print(
        "| case | seeds | wear cut (corr.) | operational ceiling | failed visits b / G (%) | partial/1k b / G |"
    )
    print("|---|---|---|---|---|---|")


def frontier(out: Path) -> None:
    """Part 2.2: guardrail verdict, wear cut and net INR/month per (level, world); the
    most aggressive passing level per world. Level 4 from batch A (n<packs>_g)."""
    import contextlib
    import io

    import matplotlib.pyplot as plt

    fr = "data/sim_v2/s10/fr"
    T = {}
    for n in (8000, 10000, 12000):
        for L in (1, 2, 3, 4, 5):
            with contextlib.redirect_stdout(io.StringIO()):
                r = guard(f"n{n}_g", n) if L == 4 else guard(f"L{L}_n{n}_g", n, g_root=fr)
            a = r["all 43-52"]
            net = {k: np.mean([x["net"][k] for x in a["rows"]]) for k in PRICE}
            T[n, L] = (a["pass"], a["cut"], net)
    print(
        "| world | level | guardrail (all seeds) | wear cut (corr.) | net INR / month low / mid / high |"
    )
    print("|---|---|---|---|---|")
    for (n, L), (ok, cut, net) in T.items():
        print(
            f"| {n:,} | {L} | {'PASS' if ok else 'fail'} | {100 * cut:.1f} % "
            f"| {net['low']:,.0f} / {net['mid']:,.0f} / {net['high']:,.0f} |"
        )
    print("\nMost aggressive passing level per world:")
    for n in (8000, 10000, 12000):
        ok = [L for L in (1, 2, 3, 4, 5) if T[n, L][0]]
        if ok:
            L = max(ok)
            print(
                f"- {n:,}: level {L}, wear cut {100 * T[n, L][1]:.1f} %, net mid {T[n, L][2]['mid']:,.0f} INR/month"
            )
        else:
            print(f"- {n:,}: no level passes")
    fig, ax = plt.subplots(figsize=(7, 4.2))
    for n, c in ((8000, "#2a6f97"), (10000, "#e07a5f"), (12000, "#6a994e")):
        xs = [100 * T[n, L][1] for L in (1, 2, 3, 4, 5)]
        ys = [T[n, L][2]["mid"] / 1e3 for L in (1, 2, 3, 4, 5)]
        ax.plot(xs, ys, "-", color=c, lw=1.2, label=f"{n:,} packs")
        for L, x, y in zip((1, 2, 3, 4, 5), xs, ys, strict=True):
            ok = T[n, L][0]
            ax.plot(x, y, "o", color=c, mfc=c if ok else "white", ms=7)
            ax.annotate(
                str(L), (x, y), textcoords="offset points", xytext=(0, 6), ha="center", fontsize=8
            )
    ax.set_xlabel("wear cut vs baseline, terminal-corrected (%)")
    ax.set_ylabel("net INR per month, mid prices (thousand)")
    ax.set_title(
        "Part 2.2 frontier, seeds 43-52 (development). Filled = passes guardrail", fontsize=9
    )
    ax.legend(fontsize=8, frameon=False)
    fig.tight_layout()
    fig.savefig(out, dpi=150)


def stations() -> None:
    """Part 2.3 do-nothing rule, OFFLINE estimate (no new run): per station, net INR/month
    (mid) from the paired runs = station wear saved - failed-visit and partial-pack cost.
    A station keeps Guardian's plan if that gain > 0 and its service is not worse (mean
    paired failed and partial difference <= 0); else it is left alone (today's behaviour).
    In-sample on the same seeds and ignores station interactions: optimistic, Proposed."""
    fr = "data/sim_v2/s10/fr"
    print(
        "| world | level | seeds | stations left alone | network net INR/month mid: all / rule (estimate) |"
    )
    print("|---|---|---|---|---|")
    for n, L in ((8000, 3), (10000, 1), (12000, 2)):
        P = [
            x for x in pair(f"n{n}_b", f"L{L}_n{n}_g", g_root=fr) if "station_wear" in x[1]["probe"]
        ]
        ns = len(P[0][1]["probe"]["station_wear"])
        gain = np.zeros((len(P), ns))
        bad = np.zeros((len(P), ns))
        for i, (_, b, g) in enumerate(P):
            wb = np.array(b["probe"]["station_wear"])
            wg = np.array(g["probe"]["station_wear"])
            fb = np.array([b["probe"]["station_fail"].get(str(s), [0, 0])[1] for s in range(ns)])
            fg = np.array([g["probe"]["station_fail"].get(str(s), [0, 0])[1] for s in range(ns)])
            pb = np.bincount([d["station"] for d in b["partial_diag"]], minlength=ns)
            pg = np.bincount([d["station"] for d in g["partial_diag"]], minlength=ns)
            gain[i] = MONTH * (
                (wb - wg) * PRICE["mid"] / 20.0
                - (fg - fb) * FAIL_INR["mid"]
                - (pg - pb) * PART_INR["mid"]
            )
            bad[i] = (fg - fb) + (pg - pb)
        g_m, risk = gain.mean(axis=0), bad.mean(axis=0) > 0
        keep = (g_m > 0) & ~risk
        print(
            f"| {n:,} | {L} | {','.join(str(x[0]) for x in P)} | {int((~keep).sum())} of {ns} | {g_m.sum():,.0f} / {g_m[keep].sum():,.0f} |"
        )
    print(
        "\nStation wear is not terminal-corrected; service flags use failed visits + partial"
        " handouts per station. Only seeds whose baseline run recorded per-station wear."
        " Development."
    )


def shops() -> None:
    """Part 2.4: shop swap income vs the same seed's baseline (Session A method), N_min,
    level 3 (the guardrail-passing level): worst and median shop."""
    P = pair("n8000_b", "L3_n8000_g", g_root="data/sim_v2/s10/fr")
    D = []
    for _, b, g in P:
        gv = np.array(g["shop_visits_daily"], float).sum(axis=0)
        bv = np.array(b["shop_visits_daily"], float).sum(axis=0)
        D.append((gv - bv) / np.maximum(bv, 1.0))
    D = np.array(D)
    per = D.mean(axis=0)
    w = int(np.argmin(per))
    print(
        f"Shops: {D.shape[1]}, seeds {len(P)}. Income change vs baseline (mean over seeds): "
        f"worst shop {100 * per[w]:+.1f} % (shop {w}; seed range {100 * D[:, w].min():+.1f} to "
        f"{100 * D[:, w].max():+.1f} %), median shop {100 * np.median(per):+.1f} %, "
        f"shops losing > 10 %: {int((per < -0.10).sum())}. Development."
    )


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "guard":
        guard(
            sys.argv[2],
            int(sys.argv[3]) if len(sys.argv) > 3 else 8000,
            g_root=sys.argv[4] if len(sys.argv) > 4 else None,
        )
    elif cmd == "stations":
        stations()
    elif cmd == "shops":
        shops()
    elif cmd == "frontier":
        frontier(Path("docs/figures/p2_frontier.png"))
    elif cmd == "pcause":
        pcause(sys.argv[2], sys.argv[3], Path("docs/figures/p2_partial_cause.png"))
    elif cmd == "sens":
        sens()
    elif cmd == "tornado":
        tornado(Path("docs/figures/p1b_tornado.png"))
    elif cmd == "summer":
        head()
        simple("Feb-Mar (start 1 Feb)", "n8000_b", "n8000_g")
        simple("May (start 1 May)", "sum_b", "sum_g")
    elif cmd == "surge":
        head()
        for n in (8000, 10000):
            simple(f"seed 45, {n} packs", f"n{n}_b", f"n{n}_g", [45])
            simple(f"other seeds, {n} packs", f"n{n}_b", f"n{n}_g", [s for s in SEEDS if s != 45])
