"""Record the twin demo (bg.demo.record): baseline, Guardian, Guardian without notifications.

    python scripts/demo_record.py                      # 20k, demo/scenario.yaml -> recordings/full
    python scripts/demo_record.py --batteries 2000 --warmup-days 3 --name mini

The three sides run in parallel processes (same seed). Then draw the warm-up figures with
any Python that has matplotlib: python scripts/warmup_figures.py demo/recordings/<name>
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bg.common.config import project_root  # noqa: E402
from bg.demo.record import SIDES, load_scenario, record_side, write  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default=None)
    ap.add_argument("--batteries", type=int, default=None)
    ap.add_argument("--warmup-days", type=int, default=None)
    ap.add_argument("--unannounced", action="store_true", help="closure without notice")
    ap.add_argument("--name", default="full")
    a = ap.parse_args()
    sc = load_scenario(Path(a.scenario) if a.scenario else None)
    if a.warmup_days is not None:
        sc["warmup_days"] = a.warmup_days
    if a.unannounced:
        sc["closure"]["announced"] = False
    n = a.batteries or int(sc["batteries"])
    sc["batteries"] = n
    with ProcessPoolExecutor(len(SIDES)) as ex:
        futs = {s: ex.submit(record_side, s, sc, n) for s in SIDES}
        sides = {s: f.result() for s, f in futs.items()}
    out = project_root() / "demo" / "recordings" / a.name
    write(out, sides, sc)
    for s, rec in sides.items():
        print(s, "wall", rec["wall_s"], "s", [d["end"] for d in rec["days"]])
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
