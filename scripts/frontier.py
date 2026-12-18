"""Session 8 frontier experiment: reserve dial x nudge policy.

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
    "spot": ["--nudges", "learn"],
    "full": ["--nudges", "learn", "--set", "nudge.habits=1"],
}
PACK_RUPEES_PER_POINT = 20000.0 / 20.0  # pack cost / (100 - EOL 80 %) per % SoH point
COIN_RUPEES = None  # filled from params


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


def metrics(d: Path, b: dict) -> dict:
    m = json.loads((d / "meta.json").read_text())
    n = m.get("nudges", {})
    rp = m["ripples"]
    wb, fl = b["truth_wear"], b["floor_wear"]
    ceil = (wb - fl) / wb
    cut = 1 - m["truth_wear"] / wb
    hab = n.get("habits", {})
    bs = m["bookings_sim"]
    shown = bs["kept"] + bs["no_show"] + bs["elsewhere"]
    days, drv = m["days"], m["drivers"]
    coins = n.get("coins_paid", 0)
    cas = rp["cascades"]
    ev = sum(v["events"] for v in cas.values())
    return {
        "wear_cut": 100 * cut,
        "ceiling_share": 100 * cut / ceil,
        "partial": m["partial_per_1k_pairs"],
        "stranded": m["stranded"],
        "wait_mean": rp["wait_mean_min"],
        "wait_p90": rp["wait_p90_min"],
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
        "coins_by_week": n.get("coins_by_week", {}),
        "slot_share_by_day": n.get("slot_share_by_day", {}),
        "habit_strength": n.get("habit_strength", 0.0),
    }


def report(root: Path, seeds, levels, policies, tag: str) -> dict:
    global COIN_RUPEES
    from bg.common.config import load_params
    from bg.learn.coins import CoinRates

    COIN_RUPEES = CoinRates.from_params(load_params()).company_rupees_per_coin
    base = {s: json.loads((root / f"base_{s}" / "meta.json").read_text()) for s in seeds}
    rows: dict = {}
    for lv in levels:
        for p in policies:
            ms = [
                metrics(root / f"L{lv:02d}_{p}_{s}", base[s])
                for s in seeds
                if (root / f"L{lv:02d}_{p}_{s}" / "meta.json").exists()
            ]
            if ms:
                rows[(lv, p)] = {
                    k: float(np.mean([x[k] for x in ms]))
                    for k in ms[0]
                    if not isinstance(ms[0][k], dict)
                } | {"runs": ms}
    bl = {
        "partial": float(np.mean([base[s]["partial_per_1k_pairs"] for s in seeds])),
        "stranded": float(np.mean([base[s]["stranded"] for s in seeds])),
        "wait_p90": float(np.mean([base[s]["ripples"]["wait_p90_min"] for s in seeds])),
        "wait_mean": float(np.mean([base[s]["ripples"]["wait_mean_min"] for s in seeds])),
        "ceiling": float(
            np.mean([100 * (1 - base[s]["floor_wear"] / base[s]["truth_wear"]) for s in seeds])
        ),
        "gini": float(np.mean([base[s]["traffic_gini"] for s in seeds])),
        "compliance": float(np.mean([base[s]["ripples"]["shop_compliance_mean"] for s in seeds])),
    }
    print(
        f"\nBaseline ({tag}): partial/1k {bl['partial']:.2f}, stranded {bl['stranded']:.1f}, "
        f"wait mean {bl['wait_mean']:.2f} / P90 {bl['wait_p90']:.2f} min, Gini {bl['gini']:.3f}"
        f"; oracle floor -> ceiling wear cut {bl['ceiling']:.1f} %"
    )
    print(
        "\n| level | q | policy | wear cut | of ceiling | partial/1k | stranded | wait mean/P90 "
        "| offers/drv-wk | booking yes | no-show | slots | coins/drv-day | coins INR / "
        "saving INR | compliance | Gini | cascade | broken | pass |"
    )
    print("|" + "---|" * 19)
    passing = []
    for (lv, p), r in sorted(rows.items()):
        ok = (
            r["partial"] <= 1.1 * bl["partial"]
            and r["stranded"] <= bl["stranded"]
            and r["wait_p90"] <= bl["wait_p90"] + 5
            and r["coin_rupees"] <= r["saving_rupees"]
        )
        if ok and p == "full":
            passing.append(lv)
        print(
            f"| {lv} | {LEVELS[lv][0]:.2f} | {p} | {r['wear_cut']:.1f} % | "
            f"{r['ceiling_share']:.0f} % | {r['partial']:.2f} | {r['stranded']:.1f} | "
            f"{r['wait_mean']:.2f}/{r['wait_p90']:.2f} | {r['offers_dw']:.2f} | "
            f"{r['book_acc']:.2f} | {r['no_show']:.2f} | {r['slots']:.0f} | "
            f"{r['coins_dd']:.1f} | {r['coin_rupees']:.0f} / {r['saving_rupees']:.0f} | "
            f"{r['compliance']:.3f} | {r['gini']:.3f} | {r['cascade']:.1f} | "
            f"{r['broken']:.1f} | {'yes' if ok else 'no'} |"
        )
    op = max(passing) if passing else None
    print(f"\nFull habit system passes at levels {passing}; operating point (strictest): {op}")
    figures(rows, bl, policies, tag)
    return {"rows": rows, "baseline": bl, "passing": passing, "op": op}


def figures(rows, bl, policies, tag: str) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    col = {"off": "#7a7a7a", "spot": "#2a7fbf", "full": "#d9622b"}
    for fig_i, (yk, ylab, bly) in enumerate(
        (
            ("partial", "partial swaps per 1k pair-swaps", bl["partial"]),
            ("wait_p90", "P90 wait (min)", bl["wait_p90"]),
        )
    ):
        fig, ax = plt.subplots(figsize=(8, 5))
        for p in policies:
            pts = sorted((lv, r) for (lv, q), r in rows.items() if q == p)
            if not pts:
                continue
            x = [r["wear_cut"] for _, r in pts]
            y = [r[yk] for _, r in pts]
            ax.plot(x, y, "-o", color=col[p], label=f"Guardian, nudges {p}", ms=4)
            for lv, r in pts:
                lab = f"L{lv}" + (f"\n{r['coins_dd']:.0f}c" if p == "full" else "")
                ax.annotate(
                    lab,
                    (r["wear_cut"], r[yk]),
                    fontsize=6,
                    color=col[p],
                    xytext=(3, 3),
                    textcoords="offset points",
                )
        ax.scatter([0], [bly], marker="s", color="k", zorder=5, label="baseline")
        ax.axvline(bl["ceiling"], color="k", ls="--", lw=1, label="oracle floor (ceiling)")
        ax.axhline(
            1.1 * bly if yk == "partial" else bly + 5,
            color="#999",
            ls=":",
            lw=1,
            label="pass limit",
        )
        ax.set_xlabel("wear cut vs baseline (%)")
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
    ap.add_argument("cmd", choices=["run", "report"])
    ap.add_argument("root")
    ap.add_argument("--seeds", type=int, nargs="+", required=True)
    ap.add_argument("--levels", default="1-15")
    ap.add_argument("--policies", nargs="+", default=["off", "spot", "full"])
    ap.add_argument("--days", type=float, default=14)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--tag", default="pass1")
    ap.add_argument("--extra", nargs="*", default=[])
    a = ap.parse_args()
    root = Path(a.root)
    lv = parse_levels(a.levels)
    if a.cmd == "run":
        run(root, jobs(root, a.seeds, lv, a.policies, a.days, a.extra), a.workers)
    else:
        res = report(root, a.seeds, lv, a.policies, a.tag)
        (root / f"report_{a.tag}.json").write_text(
            json.dumps(
                {
                    "passing": res["passing"],
                    "op": res["op"],
                    "baseline": res["baseline"],
                    "rows": {
                        f"{k[0]}_{k[1]}": {kk: vv for kk, vv in v.items() if kk != "runs"}
                        for k, v in res["rows"].items()
                    },
                },
                indent=1,
            )
        )
    sys.exit(0)
