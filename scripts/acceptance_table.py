"""Acceptance table for a report set: wear cut, partial swaps per 1k pairs, stranded.

python scripts/acceptance_table.py data/sim_v2/fresh 6042 7042 8042 9042 10042
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np


def main(d: Path, seeds: list[str]) -> None:
    rows = []
    print(
        "| seed | wear cut | partial per 1k pairs b / G (x) | stranded b / G (x) | "
        "travel min/visit b / G | valve on / baseline hours |"
    )
    print("|---|---|---|---|---|---|")
    for sd in seeds:
        b = json.loads((d / f"b{sd}" / "meta.json").read_text())
        s = json.loads((d / f"s{sd}" / "meta.json").read_text())
        cut = 100 * (1 - s["truth_wear"] / b["truth_wear"])
        pb, ps = b["partial_per_1k_pairs"], s["partial_per_1k_pairs"]
        sb, ss = b["stranded"], s["stranded"]
        rows.append((cut, pb, ps, sb, ss))
        print(
            f"| {sd} | {cut:.1f} % | {pb} / {ps} ({ps / max(pb, 1e-9):.2f}) | {sb} / {ss} "
            f"({ss / max(sb, 1e-9):.2f}) | {b['v2']['travel_min'] / b['v2']['visits']:.1f} / "
            f"{s['v2']['travel_min'] / s['v2']['visits']:.1f} | {s.get('valve_switches_on')} / "
            f"{s.get('service_first_baseline_hours')} |"
        )
    r = np.array(rows)
    cut, pb, ps, sb, ss = r.T
    ok1 = ps.mean() <= 1.10 * pb.mean()
    ok2 = ss.mean() <= 1.05 * sb.mean()
    ok3 = bool(
        (ps <= 1.5 * np.maximum(pb, 1e-9)).all() and (ss <= 1.5 * np.maximum(sb, 1e-9)).all()
    )
    print(f"\nwear cut mean {cut.mean():.1f} % (range {cut.min():.1f}-{cut.max():.1f})")
    print(
        f"partial per 1k pairs: baseline {pb.mean():.2f}, Guardian {ps.mean():.2f}, "
        f"limit {1.10 * pb.mean():.2f} -> {'PASS' if ok1 else 'FAIL'}"
    )
    print(
        f"stranded: baseline {sb.mean():.1f}, Guardian {ss.mean():.1f}, limit "
        f"{1.05 * sb.mean():.1f} -> {'PASS' if ok2 else 'FAIL'}"
    )
    print(f"no seed above 1.5x on either -> {'PASS' if ok3 else 'FAIL'}")
    print("OVERALL:", "PASS" if ok1 and ok2 and ok3 else "FAIL")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])
