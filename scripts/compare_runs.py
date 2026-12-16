"""Mean (range) over seeds of wear cut, partial swaps per 1k pair-swaps and stranded, for
several run sets against one baseline set.

    python scripts/compare_runs.py data/sim_v2/t_base data/sim_v2/t_frozen ... -- 43 44 ...
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np


def mr(x) -> str:
    x = np.asarray(x, float)
    return f"{x.mean():.3g} ({x.min():.3g}-{x.max():.3g})"


def main(base: Path, sets: list[Path], seeds: list[str]) -> None:
    B = {s: json.loads((base / f"s{s}" / "meta.json").read_text()) for s in seeds}
    print(
        "| run set | wear cut % | partial per 1k pairs | stranded | pauses per station-day "
        "| pause min per day |"
    )
    print("|---|---|---|---|---|---|")
    print(
        f"| {base.name} | - | {mr([B[s]['partial_per_1k_pairs'] for s in seeds])} | "
        f"{mr([B[s]['stranded'] for s in seeds])} | - | - |"
    )
    for d in sets:
        M = {s: json.loads((d / f"s{s}" / "meta.json").read_text()) for s in seeds}
        cut = [100 * (1 - M[s]["truth_wear"] / B[s]["truth_wear"]) for s in seeds]
        print(
            f"| {d.name} | {mr(cut)} | {mr([M[s]['partial_per_1k_pairs'] for s in seeds])} | "
            f"{mr([M[s]['stranded'] for s in seeds])} | "
            f"{mr([M[s].get('t2_pauses_per_station_day', 0) for s in seeds])} | "
            f"{mr([M[s].get('t2_pause_min', 0) / M[s]['days'] for s in seeds])} |"
        )


if __name__ == "__main__":
    i = sys.argv.index("--")
    paths = [Path(x) for x in sys.argv[1:i]]
    main(paths[0], paths[1:], sys.argv[i + 1 :])
