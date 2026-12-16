"""FastAPI app. Day 1: health, ingest stats, live state. Day 2: damage ledger and scores.
Day 4: versioned views under /v1 (shop / driver / company, role-based API keys)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
import redis.asyncio as aioredis
from fastapi import FastAPI

from bg.api.auth import require
from bg.api.routes import batteries, health, ledger, planning, stations, stats
from bg.api.v1 import company, demo, driver, live, login, shop, sim_story
from bg.common.config import settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    cfg = settings()
    app.state.pg = await asyncpg.create_pool(cfg.pg_dsn, min_size=1, max_size=5)
    app.state.redis = aioredis.from_url(cfg.redis_url, decode_responses=True)
    try:
        yield
    finally:
        await app.state.pg.close()
        await app.state.redis.aclose()


DESCRIPTION = """
Battery Guardian: a wear ledger and a just-in-time charging scheduler for a battery-swap
network. All numbers come from a simulation model unless a field says otherwise.

**Auth:** send `X-API-Key`: a static key or a token from `POST /v1/auth/login`. Access is
per identity: a driver sees only their own account, a shop only its own station, the
company everything. Demo keys (local only): `demo-shop` (STN0012), `demo-driver`
(DRV000001), `demo-company`. Production would use Battery Smart's phone + OTP login.

**Pagination:** list endpoints take `limit` and `offset` and return
`{items, total, limit, offset, next_offset}`.

**Time:** "now" is the latest swap in the database, so fast-forward data behaves like live.
"""

TAGS = [
    {"name": "v1: shop", "description": "One station: shelf slots, next actions, hand-over"},
    {"name": "v1: driver", "description": "Pack, nearby stations, intents, coins, offers"},
    {"name": "v1: company", "description": "Wear by station, RM list, savings, loyalty, capacity"},
    {"name": "v1: data", "description": "Forecast, plan, ledger and scores (company key)"},
    {"name": "v1: live", "description": "Live map WebSocket, live stats, sim clock, sources"},
]

app = FastAPI(
    title="Battery Guardian API",
    version="0.4.0",
    description=DESCRIPTION,
    openapi_tags=TAGS,
    lifespan=lifespan,
)
# Unversioned Day 1-3 routes (kept for scripts and tests).
app.include_router(health.router)
app.include_router(stats.router)
app.include_router(batteries.router)
app.include_router(stations.router)
app.include_router(ledger.router)
app.include_router(planning.router)
# /v1
app.include_router(login.router)
app.include_router(demo.router)
app.include_router(demo.notif_router)
app.include_router(shop.router)
app.include_router(driver.router)
app.include_router(company.router)
app.include_router(live.router)
app.include_router(sim_story.router)  # sim_only
for r in (batteries.router, stations.router, ledger.router, planning.router):
    app.include_router(r, prefix="/v1", tags=["v1: data"], dependencies=[require("company")])
