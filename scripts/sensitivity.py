"""Sensitivity table for the wear reduction (sweeps: 5k packs x 7 days, seed 1042, May,
no ledger: truth wear + counters only). Reads data/proof/seed1042_sw_*/meta.json.

    python scripts/sensitivity.py      -> docs/figures/sensitivity.json + table on stdout
Plot with: C:/Python39/python.exe scripts/plot_sensitivity.py
"""

from __future__ import annotations

import json

from bg.common.config import project_root

ROOT = project_root() / "data" / "proof"


def meta(tag: str) -> dict:
    return json.loads((ROOT / f"seed1042_{tag}" / "meta.json").read_text())


def row(group: str, case: str, b: str, s: str) -> dict:
    mb, ms = meta(b), meta(s)
    stock = (mb["batteries"] - mb["drivers"]) * mb["days"] / mb["swaps"]
    return {
        "group": group,
        "case": case,
        "packs_in_stock_per_daily_swap": round(stock, 3),
        "wear_baseline": mb["truth_total"],
        "wear_scheduler": ms["truth_total"],
        "wear_reduction_pct": round(100 * (1 - ms["truth_total"] / mb["truth_total"]), 1),
        "partial_swaps_baseline": mb["partial_swaps"],
        "partial_swaps_scheduler": ms["partial_swaps"],
        "stranded_baseline": mb["stranded"],
        "stranded_scheduler": ms["stranded"],
        "blocked_by_closure_baseline": mb["blocked_by_closure"],
        "blocked_by_closure_scheduler": ms["blocked_by_closure"],
        "swaps_baseline": mb["swaps"],
        "swaps_scheduler": ms["swaps"],
    }


def main() -> None:
    ref = ("sw_base", "sw_sched")
    rows = [
        row("reference", "current (10 % 24 h, spare 2, no noise, automatic)", *ref),
        row("stock", "high: drivers x0.8", "sw_dpb0.29630_b", "sw_dpb0.29630_s"),
        row("stock", "current", *ref),
        row("stock", "low: drivers x1.25", "sw_dpb0.46296_b", "sw_dpb0.46296_s"),
        row("hours", "all 08-22", "sw_h24_0_b", "sw_h24_0_s"),
        row("hours", "mixed (10 % 24 h)", *ref),
        row("hours", "all 24 h", "sw_h24_1_b", "sw_h24_1_s"),
    ]
    for k in (0, 1):
        rows.append(row("spare packs", str(k), "sw_base", f"sw_spare{k}"))
    rows.append(row("spare packs", "2", *ref))
    rows.append(row("spare packs", "4", "sw_base", "sw_spare4"))
    rows.append(row("forecast noise", "0 %", *ref))
    for n in ("0.3", "0.5"):
        rows.append(
            row("forecast noise", f"+/-{round(float(n) * 100)} %", "sw_base", f"sw_noise{n}")
        )
    for c in ("0.3", "0.6", "0.9"):
        rows.append(
            row("compliance", f"advisory {round(float(c) * 100)} %", "sw_base", f"sw_comp{c}")
        )
    rows.append(row("compliance", "automatic (100 %)", *ref))
    out = project_root() / "docs" / "figures" / "sensitivity.json"
    out.write_text(
        json.dumps(
            {"note": "5k packs x 7 days, seed 1042, May, no ledger (truth wear)", "rows": rows},
            indent=1,
        )
    )
    print(
        "| group | case | stock/daily swap | wear cut | partial b -> s "
        "| stranded b/s | blocked b/s |"
    )
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        print(
            f"| {r['group']} | {r['case']} | {r['packs_in_stock_per_daily_swap']} | "
            f"{r['wear_reduction_pct']} % | {r['partial_swaps_baseline']} -> "
            f"{r['partial_swaps_scheduler']} | {r['stranded_baseline']}/{r['stranded_scheduler']}"
            f" | {r['blocked_by_closure_baseline']}/{r['blocked_by_closure_scheduler']} |"
        )


if __name__ == "__main__":
    main()
