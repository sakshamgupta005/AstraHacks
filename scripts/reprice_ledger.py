"""Re-price stored wear_ledger rows after a pack-cost change (idempotent).

    python scripts/reprice_ledger.py

rupees = wear_pct / (100 - eol_soh_pct) x ledger.money.pack_cost_rupees, the same formula
as bg.ledger.scores.ScoreParams.rupees. Then refreshes the daily continuous aggregates.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bg.common.config import load_params, settings  # noqa: E402
from bg.ledger.scores import ScoreParams  # noqa: E402


async def main() -> None:
    sp = ScoreParams.from_params(load_params())
    conn = await asyncpg.connect(settings().pg_dsn)
    try:
        before = await conn.fetchval("SELECT coalesce(sum(rupees), 0) FROM wear_ledger")
        await conn.execute(
            "UPDATE wear_ledger SET rupees = wear_pct / $1::float8 * $2::float8",
            sp.fade_budget,
            sp.pack_cost,
        )
        after = await conn.fetchval("SELECT coalesce(sum(rupees), 0) FROM wear_ledger")
        for v in ("ledger_daily_battery", "ledger_daily_station", "ledger_daily_driver"):
            await conn.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, NULL)")
        print(f"pack cost {sp.pack_cost:.0f}: ledger total {before:,.0f} -> {after:,.0f} INR")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
