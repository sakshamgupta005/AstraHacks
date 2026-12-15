"""After the overnight chain: publish the twin demo to `experiments` and append the measured
numbers (twin demo + headline re-run) to docs/progress.md.

    python scripts/overnight_report.py demo/recordings/full data/proof/seed1042_h5*
"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

import asyncpg

from bg.common.config import settings


def twin(rec: Path) -> tuple[dict, str]:
    meta = json.loads((rec / "meta.json").read_text(encoding="utf-8"))
    ends = meta["day_end"]
    keys = ("rupees_lost", "stranded", "packs_full", "partial_swaps", "wait_min", "wasted_trips")
    lines = [
        f"### Twin demo recording ({meta['batteries']:,} packs, seed {meta['seed']}, "
        f"{meta['warmup_days']}-day warm-up from {meta['warmup_start']}, demo from "
        f"{meta['demo_start']}) — measured",
        f"Closure: {meta['closure']['station_id']} on day {meta['closure']['day']} "
        f"({meta['closure']['habitual_drivers']} habitual drivers), neighbour "
        f"{meta['closure']['neighbour_id']}. Wall time per side (s): {meta['wall_s']}.",
        "",
        "| side | day | " + " | ".join(keys) + " |",
        "|---|---|" + "---|" * len(keys),
    ]
    for side, days in ends.items():
        for i, e in enumerate(days):
            lines.append(
                f"| {side} | {i + 1} (cumulative) | " + " | ".join(str(e[k]) for k in keys) + " |"
            )
    return meta, "\n".join(lines)


def headline(dirs: list[Path]) -> str:
    rows = [
        "### Headline re-run (20k × 14 d, seed 1042, current code, spare packs 2) — measured",
        "",
        "| run | wear (truth) | cut | stranded | partial |",
        "|---|---|---|---|---|",
    ]
    base = {}
    for d in dirs:
        m = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        if "baseline" in d.name:
            base["_dec" if "_dec" in d.name else ""] = m["truth_total"]
    for d in dirs:
        m = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        b = base.get("_dec" if "_dec" in d.name else "")
        cut = f"{100 * (1 - m['truth_total'] / b):.1f} %" if b and "baseline" not in d.name else "—"
        rows.append(
            f"| {d.name} | {m['truth_total']:.1f} | {cut} | {m['stranded']} "
            f"| {m['partial_swaps']} |"
        )
    return "\n".join(rows)


async def publish(meta: dict) -> None:
    c = await asyncpg.connect(settings().pg_dsn)
    await c.execute(
        "INSERT INTO experiments (experiment_id, name, payload) VALUES ($1, 'twin-demo', $2)",
        uuid.uuid4().hex[:12],
        json.dumps(meta),
    )
    await c.close()


def main() -> None:
    rec, dirs = Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]
    meta, tw = twin(rec)
    asyncio.run(publish(meta))
    text = "\n\n## Overnight chain results\n\n" + tw + "\n\n" + headline(dirs) + "\n"
    p = Path("docs/progress.md")
    p.write_text(p.read_text(encoding="utf-8").rstrip("\n") + text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
