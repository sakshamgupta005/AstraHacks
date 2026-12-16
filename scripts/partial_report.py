"""Partial-swap noise table and cause breakdown (evaluation; sim ground truth).

python scripts/partial_report.py data/sim_v2/noise 43 44 45 46 47
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

import numpy as np


def load(d: Path, tag: str, seed: str) -> dict:
    return json.loads((d / f"{tag}{seed}" / "meta.json").read_text())


def main(d: Path, seeds: list[str]) -> None:
    rows = []
    excess: collections.Counter = collections.Counter()
    causes: dict = collections.defaultdict(collections.Counter)
    cause_tot: collections.Counter = collections.Counter()
    hours: collections.Counter = collections.Counter()
    share_err = []
    for sd in seeds:
        b, s = load(d, "b", sd), load(d, "s", sd)
        rows.append((sd, b, s))
        bc = collections.Counter((x["station"]) for x in b["partial_diag"])
        sc = collections.Counter((x["station"]) for x in s["partial_diag"])
        for st in set(bc) | set(sc):
            ex = sc[st] - bc[st]
            if ex <= 0:
                continue
            excess[st] += ex
            # attribute the excess in proportion to Guardian's causes at that station
            gs = [x for x in s["partial_diag"] if x["station"] == st]
            cc = collections.Counter(x["cause"] for x in gs)
            for c, n in cc.items():
                w = ex * n / len(gs)
                causes[st][c] += w
                cause_tot[c] += w
            for x in gs:
                hours[x["hour"]] += ex / len(gs)
        est, tru = np.array(s["pair_share_est"]), np.array(s["pair_share_true"])
        share_err.append(np.abs(est - tru))
    print(
        "| seed | baseline partial (per 1k pairs) | Guardian partial (per 1k pairs) | "
        "stranded b / G |"
    )
    print("|---|---|---|---|")
    for sd, b, s in rows:
        print(
            f"| {sd} | {b['partial_swaps']} ({b['partial_per_1k_pairs']}) | "
            f"{s['partial_swaps']} ({s['partial_per_1k_pairs']}) | {b['stranded']} / "
            f"{s['stranded']} |"
        )
    for k, lab in (("partial_swaps", "partial"), ("partial_per_1k_pairs", "per 1k pairs")):
        bv = [r[1][k] for r in rows]
        sv = [r[2][k] for r in rows]
        print(
            f"| mean (range), {lab} | {np.mean(bv):.1f} ({min(bv)}-{max(bv)}) | "
            f"{np.mean(sv):.1f} ({min(sv)}-{max(sv)}) | |"
        )
    tot = sum(cause_tot.values())
    names = {
        "a": "planned too late",
        "b": "pair split",
        "c": "reserve too small",
        "d": "true stock-out",
    }
    print(
        "\nexcess Guardian partials by cause:",
        {names[c]: f"{v:.0f} ({100 * v / tot:.0f} %)" for c, v in cause_tot.most_common()},
    )
    print("excess by local hour:", {h: round(v) for h, v in sorted(hours.items())})
    print(
        "pair-share error |est - true|: mean", round(float(np.mean(np.concatenate(share_err))), 3)
    )
    print("\n| station | excess partials (5 seeds) | main cause | causes |")
    print("|---|---|---|---|")
    for st, ex in excess.most_common(10):
        cc = causes[st]
        main = names[max(cc, key=cc.get)]
        print(
            f"| STN{st:04d} | {ex} | {main} | "
            + ", ".join(f"{names[c]} {v:.0f}" for c, v in cc.most_common())
            + " |"
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])
