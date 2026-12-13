from __future__ import annotations

from fastapi import APIRouter, Request, Response

router = APIRouter(tags=["ops"])


@router.get("/health")
async def health(request: Request, response: Response) -> dict[str, str]:
    """Liveness plus a ping to Postgres and Redis. 503 if either is down."""
    out = {"status": "ok", "postgres": "ok", "redis": "ok"}
    try:
        await request.app.state.pg.fetchval("SELECT 1")
    except Exception as e:  # report, don't crash the health check
        out["postgres"] = f"error: {type(e).__name__}"
    try:
        await request.app.state.redis.ping()
    except Exception as e:
        out["redis"] = f"error: {type(e).__name__}"
    if out["postgres"] != "ok" or out["redis"] != "ok":
        out["status"] = "degraded"
        response.status_code = 503
    return out
