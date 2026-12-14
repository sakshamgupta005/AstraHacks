"""FastAPI app. Day 1: health, ingest stats, live state. Day 2: damage ledger and scores."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
import redis.asyncio as aioredis
from fastapi import FastAPI

from bg.api.routes import batteries, health, ledger, planning, stations, stats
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


app = FastAPI(title="Battery Guardian API", version="0.1.0", lifespan=lifespan)
app.include_router(health.router)
app.include_router(stats.router)
app.include_router(batteries.router)
app.include_router(stations.router)
app.include_router(ledger.router)
app.include_router(planning.router)
