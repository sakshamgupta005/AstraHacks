"""Frontier experiment (Session 8, rebuilt in Session A): reserve dial x nudge policy.

    python scripts/frontier.py run <root> --seeds 43 44 45 [--levels 1-15] [--policies ...]
    python scripts/frontier.py report <root> --seeds 43 44 45
Runs are resumable (a run with meta.json is skipped). Each seed also gets a baseline run,
which carries the oracle floor (bg sim_v2_run: floor_wear).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

# level: (cover quantile, service margin, morning floor, spare packs). Small steps at the
# cautious end (margin first, then 5-point quantile steps), 10-point steps at the strict end.
LEVELS = {
    1: (0.90, 1, 1, 2),
    2: (0.90, 0, 1, 2),
    3: (0.85, 0, 1, 2),
    4: (0.80, 0, 1, 1),
    5: (0.75, 0, 1, 1),
    6: (0.70, 0, 0, 1),
    7: (0.65, 0, 0, 1),
    8: (0.60, 0, 0, 0),
    9: (0.55, 0, 0, 0),
    10: (0.50, 0, 0, 0),
    11: (0.45, 0, 0, 0),
    12: (0.40, 0, 0, 0),
    13: (0.30, 0, 0, 0),
    14: (0.20, 0, 0, 0),
    15: (0.10, 0, 0, 0),
}
POL = {
    "off": ["--nudges", "off"],
    "spot": ["--nudges", "learn", "--set", "nudge.habits=0"],
    "full": ["--nudges", "learn", "--set", "nudge.habits=1"],
}
PACK_RUPEES_PER_POINT = 20000.0 / 20.0  # pack cost / (100 - EOL 80 %) per % SoH point
COIN_RUPEES = None  # filled from params
POINTS_PER_DAY = 20.0  # shop points per shop-day at full plan compliance (params)


def level_args(lv: int) -> list[str]:
    q, m, mf, sp = LEVELS[lv]
    return [
        "--set",
        f"scheduler.cover_quantile={q}",
        "--set",
        f"scheduler.service_first_margin={m}",
        "--set",
        f"scheduler.morning_floor={mf}",
        "--set",
        f"scheduler.spare_packs={sp}",
    ]


def jobs(root: Path, seeds, levels, policies, days, extra):
    base = [
        "uv",
        "run",
        "python",
        "scripts/sim_v2_run.py",
        "--batteries",
        "5000",
        "--days",
        str(days),
        "--no-story",
        *extra,
    ]
    out = []
    for s in seeds:
        out.append((root / f"base_{s}", base + ["--seed", str(s), "--policy", "baseline"]))
    for lv in levels:
        for p in policies:
            for s in seeds:
                out.append(
                    (
                        root / f"L{lv:02d}_{p}_{s}",
                        base
                        + ["--seed", str(s), "--policy", "scheduler", *POL[p], *level_args(lv)],
                    )
                )
    return out


def run(root: Path, todo, workers: int) -> None:
    todo = [(o, c) for o, c in todo if not (o / "meta.json").exists()]
    print(f"{len(todo)} runs, {workers} at a time", flush=True)
    t0 = time.time()

    def one(oc):
        o, c = oc
        o.parent.mkdir(parents=True, exist_ok=True)
        with open(str(o) + ".log", "w") as f:
            subprocess.run(c + ["--out", str(o)], stdout=f, stderr=subprocess.STDOUT)
        return o.name

    with ThreadPoolExecutor(workers) as ex:
        for i, _ in enumerate(ex.map(one, todo), 1):
            if i % 10 == 0 or i == len(todo):
                print(f"{i}/{len(todo)} done, {time.time() - t0:.0f} s", flush=True)
    print(f"wall {time.time() - t0:.0f} s")


WARM = 14  # warm-up days excluded from the steady state (Session A, step 1)
SHOP_RUPEES = 55.0  # partner operator's share per swap (sources.yaml economics)


def _ss(m: dict, key: str) -> float:
    """Steady-state amount of a cumulative daily series: after day WARM to the end."""
    d = m["daily"]
    end = m[{"wear": "truth_wear", "floor": "floor_wear"}[key]]
    return end - d[WARM - 1][key] if len(d) > WARM else float("nan")


def driver_days(m: dict) -> float:
    return m["drivers"] * m["days"]


def low_stock_share(m: dict) -> float:
    """Station-days starting with less than half a day of packs (stock / mean daily out)."""
    v = np.array(m["shop_visits_daily"], float)
    ppv = m["v2"]["packs_moved"] / max(m["v2"]["visits"], 1)
    out = v.mean(axis=0) * ppv
    st = np.array([x["stock"] for x in m["daily"]], float)
    if st.size == 0:
        return 0.0
    return float((st < 0.5 * np.maximum(out, 1e-9)).mean())


def classify(root: Path, seeds) -> dict:
    """ADR 023: normal vs stress worlds from the BASELINE runs only (Tukey fence)."""
    rows = {}
    for s in seeds:
        b = json.loads((root / f"base_{s}" / "meta.json").read_text())
        rows[s] = {
            "stranded_per_1k_dd": 1000.0 * b["stranded"] / driver_days(b),
            "low_stock_share": low_stock_share(b),
        }
    out = {}
    for k in ("stranded_per_1k_dd", "low_stock_share"):
        x = np.array([r[k] for r in rows.values()])
        q1, q3 = np.percentile(x, [25, 75])
        out[k] = float(q3 + 1.5 * (q3 - q1))
    stress = [
        s
        for s, r in rows.items()
        if r["stranded_per_1k_dd"] > out["stranded_per_1k_dd"]
        or r["low_stock_share"] > out["low_stock_share"]
    ]
    return {"threshold": out, "seeds": rows, "stress": stress}


def metrics(d: Path, b: dict) -> dict:
    """LEGACY (review T4): wear_cut and saving_rupees here are raw wear, not terminal-
    corrected. Only the superseded Session A rows used them; new numbers come from
    s10_report.row / s11_report (terminal-corrected)."""
    m = json.loads((d / "meta.json").read_text())
    n = m.get("nudges", {})
    rp = m["ripples"]
    wb, fl = b["truth_wear"], b["floor_wear"]
    ceil = (wb - fl) / wb
    cut = 1 - m["truth_wear"] / wb
    wb_ss, fl_ss, w_ss = _ss(b, "wear"), _ss(b, "floor"), _ss(m, "wear")
    ceil_ss = (wb_ss - fl_ss) / wb_ss
    cut_ss = 1 - w_ss / wb_ss
    hab = n.get("habits", {})
    bs = m["bookings_sim"]
    shown = bs["kept"] + bs["no_show"] + bs["elsewhere"]
    days, drv = m["days"], m["drivers"]
    coins = n.get("coins_paid", 0)
    cas = rp["cascades"]
    ev = sum(v["events"] for v in cas.values())
    # shop fairness: swap income vs the same seed's baseline, points for following the plan
    gv = np.array(m["shop_visits_daily"], float).sum(axis=0)
    bv = np.array(b["shop_visits_daily"], float).sum(axis=0)
    dlt = (gv - bv) / np.maximum(bv, 1.0)
    loss_day = np.maximum(bv - gv, 0.0) * SHOP_RUPEES / days
    fol = np.array(rp["shop_follow_daily"], float)
    pts_day = (fol.mean(axis=0) if fol.size else np.ones_like(gv)) * POINTS_PER_DAY
    worst = int(np.argmin(dlt))
    near = np.array(b.get("station_nearest_km", [0.0] * len(gv)))
    weak = (bv < 0.5 * np.median(bv)) | (near > 5.0)
    losers = [int(x) for x in np.nonzero(dlt < -0.10)[0]]
    late = m.get("late", {})
    return {
        "wear_cut": 100 * cut,
        "ceiling_share": 100 * cut / ceil,
        "wear_cut_ss": 100 * cut_ss,
        "ceiling_ss": 100 * ceil_ss,
        "ceiling_share_ss": 100 * cut_ss / ceil_ss,
        # Oracle check (fixed Session A, before choosing a level): whole run vs the baseline
        # floor, and every window vs the run's OWN floor. Not steady state vs the baseline's
        # floor: by day 14 a policy run's packs sit at other states than the baseline's, so
        # the baseline's day 14-21 floor is not a bound for it (see acceptance log).
        "beats_oracle": float(
            m["truth_wear"] < fl or m["truth_wear"] < m["floor_wear"] or w_ss < _ss(m, "floor")
        ),
        "partial": m["partial_per_1k_pairs"],
        "stranded": m["stranded"],
        "stranded_1k_dd": 1000.0 * m["stranded"] / driver_days(m),
        "wait_mean": rp["wait_mean_min"],
        "wait_p90": rp["wait_p90_min"],
        "wait_p90_peak": rp["wait_p90_peak_min"],
        "wait_p90_busiest": rp["busiest_station_peak"]["wait_p90_min"],
        "offers_dw": n.get("offers", 0) / drv / (days / 7),
        "book_acc": hab.get("booking_yes", 0) / max(hab.get("booking_offers", 0), 1),
        "no_show": bs["no_show"] / max(shown, 1),
        "slots": n.get("slots_active", 0),
        "coins_dd": coins / drv / days,
        "coin_rupees": coins * COIN_RUPEES,
        "saving_rupees": (wb - m["truth_wear"]) * PACK_RUPEES_PER_POINT,
        "compliance": rp["shop_compliance_mean"],
        "gini": m["traffic_gini"],
        "cascade": sum(v["mean_size"] * v["events"] for v in cas.values()) / max(ev, 1),
        "broken": n.get("broken_promises", 0),
        "handoffs_day": late.get("handoffs", 0) / days,
        "late": late.get("late", 0),
        "broken_res": late.get("broken", 0),
        "not_nearest": n.get("routing", {}).get("not_nearest_share", 0.0),
        "field_days": m.get("planner", {}).get("field_team_station_days", 0),
        "full_held": m.get("full_held_mean", float("nan")),
        "net_revenue": 100 * (gv.sum() - bv.sum()) / max(bv.sum(), 1.0),
        "worst_shop_delta": 100 * float(dlt[worst]),
        "worst_shop": worst,
        "worst_loss_day": float(loss_day[worst]),
        "worst_points_day": float(pts_day[worst]),
        "shops_points_short": int((pts_day < loss_day).sum()),
        "shops_losing_10": len(losers),
        "losers_weak": int(weak[losers].sum()) if losers else 0,
        "coin_rupees_drv_week": {
            int(k): v * COIN_RUPEES / drv for k, v in n.get("coins_by_week", {}).items()
        },
        "coins_by_week": n.get("coins_by_week", {}),
        "slot_share_by_day": n.get("slot_share_by_day", {}),
        "habit_strength": n.get("habit_strength", 0.0),
    }


def _mean(ms, k):
    return float(np.mean([x[k] for x in ms])) if ms else float("nan")


def report(root: Path, seeds, levels, policies, tag: str) -> dict:
    global COIN_RUPEES, POINTS_PER_DAY
    from bg.common.config import load_params
    from bg.learn.coins import CoinRates

    prm = load_params()
    COIN_RUPEES = CoinRates.from_params(prm).company_rupees_per_coin
    POINTS_PER_DAY = float(prm("coins.shop_points_plan"))  # x INR 1 per point (assumption)
    cls_f = root / "stress.json"
    cls = json.loads(cls_f.read_text()) if cls_f.exists() else {"stress": [], "threshold": {}}
    stress = set(cls["stress"]) & set(seeds)
    groups = {"normal": [s for s in seeds if s not in stress], "stress": sorted(stress)}
    base = {s: json.loads((root / f"base_{s}" / "meta.json").read_text()) for s in seeds}
    rows: dict = {}
    for lv in levels:
        for p in policies:
            ms = {
                s: metrics(root / f"L{lv:02d}_{p}_{s}", base[s])
                for s in seeds
                if (root / f"L{lv:02d}_{p}_{s}" / "meta.json").exists()
            }
            if ms:
                rows[(lv, p)] = {g: [ms[s] for s in ss if s in ms] for g, ss in groups.items()}
                rows[(lv, p)]["all"] = list(ms.values())

    def bl_of(ss):
        bb = [base[s] for s in ss]
        if not bb:
            return None
        return {
            "partial": float(np.mean([b["partial_per_1k_pairs"] for b in bb])),
            "stranded": float(np.mean([b["stranded"] for b in bb])),
            "stranded_1k_dd": float(np.mean([1000 * b["stranded"] / driver_days(b) for b in bb])),
            "wait_p90": float(np.mean([b["ripples"]["wait_p90_min"] for b in bb])),
            "wait_p90_peak": float(np.mean([b["ripples"]["wait_p90_peak_min"] for b in bb])),
            "wait_mean": float(np.mean([b["ripples"]["wait_mean_min"] for b in bb])),
            "ceiling": float(np.mean([100 * (1 - b["floor_wear"] / b["truth_wear"]) for b in bb])),
            "ceiling_ss": float(
                np.mean([100 * (1 - _ss(b, "floor") / _ss(b, "wear")) for b in bb])
            ),
            "gini": float(np.mean([b["traffic_gini"] for b in bb])),
            "full_held": float(np.mean([b.get("full_held_mean", np.nan) for b in bb])),
        }

    bls = {g: bl_of(ss) for g, ss in groups.items()}
    print(f"\n## Frontier {tag}\n")
    print(
        f"Stress rule (ADR 023, fixed from baselines): {cls.get('threshold')}; "
        f"stress seeds {sorted(stress)}, normal seeds {groups['normal']}\n"
    )
    passing = []
    out_rows = {}
    for g in ("normal", "stress"):
        bl = bls[g]
        if bl is None:
            continue
        print(
            f"\n### {g} worlds ({len(groups[g])} seeds)\n\nBaseline: partial/1k "
            f"{bl['partial']:.2f}, stranded {bl['stranded']:.1f} "
            f"({bl['stranded_1k_dd']:.1f} per 1k "
            f"driver-days), P90 wait {bl['wait_p90']:.2f} min (peak {bl['wait_p90_peak']:.2f}), "
            f"full packs held {bl['full_held']:.0f}; ceiling whole run {bl['ceiling']:.1f} %, "
            f"steady state {bl['ceiling_ss']:.1f} %\n"
        )
        print(
            "| level | q | policy | cut whole (of ceil) | cut steady (of ceil) | partial/1k | "
            "stranded | P90 wait / peak / busiest | offers/drv-wk | booking yes | no-show | "
            "slots | coins/drv-day | coins / saving INR | handoffs/day | broken res. | "
            "not nearest | field days | full held | net revenue | worst shop (pts vs loss/day) "
            "| shops -10 % (weak) | beats oracle | pass |"
        )
        print("|" + "---|" * 24)
        for (lv, p), grp in sorted(rows.items()):
            ms = grp[g]
            if not ms:
                continue
            r = {k: _mean(ms, k) for k in ms[0] if not isinstance(ms[0][k], dict)}
            if g == "normal":
                ok = (
                    r["partial"] <= 1.1 * bl["partial"]
                    and r["stranded"] <= bl["stranded"]
                    and r["wait_p90_peak"] <= bl["wait_p90_peak"] + 5
                    and r["coin_rupees"] <= r["saving_rupees"]
                    and r["beats_oracle"] == 0
                )
            else:
                ok = r["stranded"] <= 1.1 * bl["stranded"] and r["beats_oracle"] == 0
            out_rows[(g, lv, p)] = r | {"pass": ok, "runs": ms}
            print(
                f"| {lv} | {LEVELS[lv][0]:.2f} | {p} | "
                f"{r['wear_cut']:.1f} % ({r['ceiling_share']:.0f} %) | "
                f"{r['wear_cut_ss']:.1f} % ({r['ceiling_share_ss']:.0f} %) | {r['partial']:.2f} | "
                f"{r['stranded']:.1f} | {r['wait_p90']:.1f} / {r['wait_p90_peak']:.1f} / "
                f"{r['wait_p90_busiest']:.1f} | {r['offers_dw']:.2f} | {r['book_acc']:.2f} | "
                f"{r['no_show']:.2f} | {r['slots']:.0f} | {r['coins_dd']:.1f} | "
                f"{r['coin_rupees']:.0f} / {r['saving_rupees']:.0f} | {r['handoffs_day']:.1f} | "
                f"{r['broken_res']:.1f} | {100 * r['not_nearest']:.0f} % | {r['field_days']:.1f} | "
                f"{r['full_held']:.0f} | {r['net_revenue']:+.1f} % | "
                f"{r['worst_shop_delta']:+.0f} % "
                f"({r['worst_points_day']:.0f} vs {r['worst_loss_day']:.0f}) | "
                f"{r['shops_losing_10']:.1f} ({r['losers_weak']:.1f}) | {r['beats_oracle']:.1f} | "
                f"{'yes' if ok else 'no'} |"
            )
    for lv in levels:
        okn = out_rows.get(("normal", lv, "full"), {}).get("pass", False)
        oks = out_rows.get(("stress", lv, "full"), {}).get("pass", True)
        if (("normal", lv, "full") in out_rows) and okn and oks:
            passing.append(lv)
    op = max(passing) if passing else None
    print(
        f"\nFull habit system passes (normal rule + stress rule) at levels {passing}; "
        f"operating point (strictest): {op}"
    )
    figrows = {(lv, p): r for (g, lv, p), r in out_rows.items() if g == "normal"}
    if bls["normal"] is not None:
        figures(figrows, bls["normal"], policies, tag)
    return {"rows": out_rows, "baseline": bls, "passing": passing, "op": op, "classes": cls}


def figures(rows, bl, policies, tag: str) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    col = {"off": "#7a7a7a", "spot": "#2a7fbf", "full": "#d9622b"}
    for fig_i, (yk, ylab, bly) in enumerate(
        (
            ("partial", "partial swaps per 1k pair-swaps", bl["partial"]),
            ("wait_p90_peak", "P90 wait at peak (min)", bl["wait_p90_peak"]),
        )
    ):
        fig, ax = plt.subplots(figsize=(8, 5))
        for p in policies:
            pts = sorted((lv, r) for (lv, q), r in rows.items() if q == p)
            if not pts:
                continue
            x = [r["wear_cut_ss"] for _, r in pts]
            y = [r[yk] for _, r in pts]
            ax.plot(x, y, "-o", color=col[p], label=f"Guardian, nudges {p}", ms=4)
            for lv, r in pts:
                lab = f"L{lv}" + (f"\n{r['coins_dd']:.0f}c" if p == "full" else "")
                ax.annotate(
                    lab,
                    (r["wear_cut_ss"], r[yk]),
                    fontsize=6,
                    color=col[p],
                    xytext=(3, 3),
                    textcoords="offset points",
                )
        ax.scatter([0], [bly], marker="s", color="k", zorder=5, label="baseline")
        ax.axvline(bl["ceiling_ss"], color="k", ls="--", lw=1, label="oracle floor (ceiling)")
        ax.axhline(
            1.1 * bly if yk == "partial" else bly + 5,
            color="#999",
            ls=":",
            lw=1,
            label="pass limit",
        )
        ax.set_xlabel("wear cut vs baseline, steady state after day 14 (%)")
        ax.set_ylabel(ylab)
        ax.set_title(f"Reserve dial frontier ({tag}); c = coins per driver-day (full system)")
        ax.legend(fontsize=7)
        fig.tight_layout()
        fig.savefig(f"docs/figures/frontier_{tag}_{'ab'[fig_i]}.png", dpi=110)
        plt.close(fig)
    fig, ax = plt.subplots(figsize=(8, 4.5))
    for (lv, p), r in sorted(rows.items()):
        if p != "full" or lv % 3 != 1 and lv != 15:
            continue
        days = sorted({int(k) for x in r["runs"] for k in x["slot_share_by_day"]})
        y = [
            np.mean(
                [
                    x["slot_share_by_day"].get(str(dd), x["slot_share_by_day"].get(dd, 0))
                    for x in r["runs"]
                ]
            )
            for dd in days
        ]
        ax.plot(np.array(days) + 1, 100 * np.array(y), "-o", ms=3, label=f"level {lv}")
    ax.set_xlabel("day")
    ax.set_ylabel("swaps inside standing slots (%)")
    ax.set_title(f"Habit formation, full habit system ({tag})")
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(f"docs/figures/frontier_{tag}_c.png", dpi=110)
    plt.close(fig)


def parse_levels(x: str) -> list[int]:
    out = []
    for part in x.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "report", "classify"])
    ap.add_argument("root")
    ap.add_argument("--seeds", type=int, nargs="+", required=True)
    ap.add_argument("--levels", default="1-15")
    ap.add_argument("--policies", nargs="*", default=["off", "spot", "full"])
    ap.add_argument("--days", type=float, default=21)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--tag", default="pass1")
    ap.add_argument("--extra", nargs="*", default=[])
    a, unknown = ap.parse_known_args()
    a.extra = list(a.extra) + unknown  # e.g. --extra --set k=v
    root = Path(a.root)
    lv = parse_levels(a.levels)
    if a.cmd == "run":
        run(root, jobs(root, a.seeds, lv, a.policies, a.days, a.extra), a.workers)
    elif a.cmd == "classify":
        c = classify(root, a.seeds)
        (root / "stress.json").write_text(json.dumps(c, indent=1))
        print(json.dumps(c, indent=1))
    else:
        res = report(root, a.seeds, lv, a.policies, a.tag)
        (root / f"report_{a.tag}.json").write_text(
            json.dumps(
                {
                    "passing": res["passing"],
                    "op": res["op"],
                    "baseline": res["baseline"],
                    "classes": res["classes"],
                    "rows": {
                        f"{k[0]}_{k[1]}_{k[2]}": {kk: vv for kk, vv in v.items() if kk != "runs"}
                        for k, v in res["rows"].items()
                    },
                },
                indent=1,
            )
        )
    sys.exit(0)
