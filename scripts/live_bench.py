"""Sample the running stack for N minutes and print sustained numbers.

    python scripts/live_bench.py --minutes 10 [--api http://localhost:8000] [--redis redis://localhost:6379]
                                 [--project bg-demo] [--warmup-s 60]

Every 10 s: GET /v1/stats/live, the ingest telemetry hashes (msgs/s, p95 batch latency,
offset lag) and `docker stats` for the compose project. After the warm-up, reports the
median and worst of each, and the peak RAM/CPU per container. Writes JSON to data/proof/.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics as stat
import subprocess
import time
from pathlib import Path

import httpx
import redis.asyncio as aioredis


def docker_stats(project: str) -> dict[str, tuple[float, float]]:
    out = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    res = {}
    for line in out.splitlines():
        name, cpu, mem = line.split("\t")
        if not name.startswith(project + "-"):
            continue
        used = mem.split("/")[0].strip()
        val, unit = float(used.rstrip("KMGiB")), used.lstrip("0123456789.")
        mib = val * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "B": 1 / 2**20}.get(unit, 1)
        res[name[len(project) + 1 :]] = (float(cpu.rstrip("%")), round(mib, 1))
    return res


async def ingest_sample(r) -> dict:
    rate, p95, lag = 0.0, [], 0
    async for k in r.scan_iter(match="ingest:stats:*", count=5000):
        h = await r.hgetall(k)
        if h.get("stream") in ("telemetry", "telemetry.v1"):
            rate += float(h.get("msgs_per_s", 0))
            p95.append(float(h.get("batch_latency_p95_ms", 0)))
            lag += int(h.get("offset_lag") or 0)
    return {"ingest_msgs_per_s": rate, "batch_p95_ms": max(p95) if p95 else None, "offset_lag": lag}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--redis", default="redis://localhost:6379")
    ap.add_argument("--project", default="bg-demo")
    ap.add_argument("--warmup-s", type=float, default=60)
    ap.add_argument("--key", default="demo-company")
    a = ap.parse_args()
    r = aioredis.from_url(a.redis, decode_responses=True, socket_timeout=15)
    samples = []
    t0 = time.monotonic()
    async with httpx.AsyncClient(base_url=a.api, headers={"X-API-Key": a.key}, timeout=10) as c:
        while time.monotonic() - t0 < a.minutes * 60:
            s = {"t": round(time.monotonic() - t0, 1)}
            try:
                s |= (await c.get("/v1/stats/live")).json()
            except httpx.HTTPError as e:
                s["api_error"] = repr(e)
            try:
                s |= await ingest_sample(r)
            except aioredis.RedisError as e:  # one slow read must not end a 10-minute run
                s["redis_error"] = repr(e)
            s["docker"] = await asyncio.to_thread(docker_stats, a.project)
            samples.append(s)
            print(
                json.dumps(
                    {
                        k: s.get(k)
                        for k in (
                            "t",
                            "msgs_per_s",
                            "batch_p95_ms",
                            "offset_lag",
                            "ledger_lag_s",
                            "plans_per_min",
                            "batteries_live",
                        )
                    }
                ),
                flush=True,
            )
            await asyncio.sleep(10)
    await r.aclose()
    steady = [s for s in samples if s["t"] >= a.warmup_s] or samples

    def summ(key):
        v = [s[key] for s in steady if isinstance(s.get(key), int | float)]
        return {"median": stat.median(v), "worst": max(v), "min": min(v)} if v else None

    names = {n for s in steady for n in s["docker"]}
    res = {
        "minutes": a.minutes,
        "samples": len(steady),
        "msgs_per_s": summ("ingest_msgs_per_s"),
        "batch_p95_ms": summ("batch_p95_ms"),
        "offset_lag": summ("offset_lag"),
        "ledger_lag_s": summ("ledger_lag_s"),
        "plans_per_min": summ("plans_per_min"),
        "batteries_live": summ("batteries_live"),
        "containers_peak": {
            n: {
                "cpu_pct": max(s["docker"].get(n, (0, 0))[0] for s in steady),
                "mem_mib": max(s["docker"].get(n, (0, 0))[1] for s in steady),
            }
            for n in sorted(names)
        },
        "sim": steady[-1].get("sim"),
    }
    print(json.dumps(res, indent=1))
    out = Path("data/proof") / f"live_bench_{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res | {"raw": samples}, indent=1))
    print(f"wrote {out}")


if __name__ == "__main__":
    asyncio.run(main())
