from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

router = APIRouter(tags=["ops"])

_INT = {"msgs_total", "inserted_total", "invalid_total", "batches_total", "offset_lag"}
_FLOAT = {"msgs_per_s", "batch_latency_p50_ms", "batch_latency_p95_ms", "time_lag_s", "updated_at"}


def _typed(h: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in h.items():
        out[k] = int(v) if k in _INT else float(v) if k in _FLOAT else v
    return out


@router.get("/stats/ingest")
async def ingest_stats(request: Request) -> dict[str, Any]:
    """Live ingest counters, per worker/stream and summed per stream.

    Workers publish every second with a 10 s TTL, so a dead worker drops out quickly.
    """
    r = request.app.state.redis
    workers = []
    async for key in r.scan_iter(match="ingest:stats:*", count=100):
        h = await r.hgetall(key)
        if h:
            workers.append(_typed(h))
    streams: dict[str, dict[str, Any]] = {}
    for w in workers:
        s = streams.setdefault(
            w["stream"],
            {
                "workers": 0,
                "msgs_per_s": 0.0,
                "msgs_total": 0,
                "inserted_total": 0,
                "invalid_total": 0,
                "offset_lag": 0,
                "time_lag_s": 0.0,
                "batch_latency_p95_ms": 0.0,
            },
        )
        s["workers"] += 1
        for k in ("msgs_per_s", "msgs_total", "inserted_total", "invalid_total", "offset_lag"):
            s[k] += w.get(k, 0)
        s["time_lag_s"] = max(s["time_lag_s"], w.get("time_lag_s", 0.0))
        s["batch_latency_p95_ms"] = max(
            s["batch_latency_p95_ms"], w.get("batch_latency_p95_ms", 0.0)
        )
    return {"streams": streams, "workers": workers}
