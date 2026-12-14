"""Publish proof-run results to the `experiments` table (served by /experiments/latest).

    python scripts/publish_experiment.py --name day3-finish data/proof/seed1042 ... \
        [--extra docs/figures/sensitivity.json]

Each run directory contributes meta.json, results.json and forecast_eval.json (if present).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from pathlib import Path

import asyncpg

from bg.common.config import settings


def collect(dirs: list[str], extra: list[str]) -> dict:
    runs = {}
    for d in map(Path, dirs):
        r = {}
        for f in ("meta", "results", "forecast_eval"):
            p = d / f"{f}.json"
            if p.exists():
                r[f] = json.loads(p.read_text())
        runs[d.name] = r
    out = {"runs": runs}
    for e in extra:
        out[Path(e).stem] = json.loads(Path(e).read_text())
    return out


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--extra", action="append", default=[])
    ap.add_argument("dirs", nargs="+")
    a = ap.parse_args()
    payload = collect(a.dirs, a.extra)
    conn = await asyncpg.connect(settings().pg_dsn)
    try:
        eid = uuid.uuid4().hex[:12]
        await conn.execute(
            "INSERT INTO experiments (experiment_id, name, payload) VALUES ($1, $2, $3::jsonb)",
            eid,
            a.name,
            json.dumps(payload),
        )
        print(f"published {eid} ({a.name}, {len(payload['runs'])} runs)")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
