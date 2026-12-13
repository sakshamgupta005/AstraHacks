"""Day 1 acceptance test: realtime sim at 50k batteries -> Redpanda -> ingest -> Timescale/Redis.

Phases
1. Drain: start ingest workers and wait until they have no backlog.
2. Sustained: realtime sim (default 50k batteries, 30 s cadence) for 10 minutes.
3. Burst: realtime sim at 3x rate (report interval 10 s) for 60 s.

For each phase (after a warm-up) it reports, from the workers' per-batch metrics:
- sustained msgs/s ingested (telemetry stream)
- p50 / p95 / max batch write latency (parse + DB + Redis + commit)
- max consumer time lag (commit time - Kafka timestamp of the oldest message in a batch)
- max offset lag (messages) sampled every second
- rows actually added to the telemetry table

Targets: >= 1,700 msgs/s sustained, lag < 5 s. Results go to data/loadcheck/*.json.
Requires `make up`. Usage: uv run python scripts/loadcheck.py [--minutes 10] [--workers 1]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import asyncpg
import redis.asyncio as aioredis

from bg.common.config import project_root, settings

TARGET_RATE = 1700.0
TARGET_LAG_S = 5.0


def spawn(args: list[str], log_path: Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(log_path, "w", encoding="utf-8")  # noqa: SIM115 - closed with the process
    return subprocess.Popen(
        [sys.executable, *args], stdout=f, stderr=subprocess.STDOUT, cwd=project_root()
    )


async def telemetry_rows(pg: asyncpg.Pool) -> int:
    # Exact count is fine at load-check scale (a few million rows).
    return int(await pg.fetchval("SELECT count(*) FROM telemetry"))


async def offset_lag(r: aioredis.Redis) -> int:
    total = 0
    async for key in r.scan_iter(match="ingest:stats:*:telemetry"):
        v = await r.hget(key, "offset_lag")
        total += int(v or 0)
    return total


async def wait_drained(r: aioredis.Redis, timeout_s: float = 600) -> None:
    t0 = time.monotonic()
    seen_stats = False
    while time.monotonic() - t0 < timeout_s:
        await asyncio.sleep(2)
        keys = [k async for k in r.scan_iter(match="ingest:stats:*:telemetry")]
        if not keys:
            continue
        seen_stats = True
        lag = await offset_lag(r)
        print(f"  drain: offset lag {lag}")
        if lag == 0:
            return
    if not seen_stats:
        raise RuntimeError("ingest workers never reported stats; see data/loadcheck/ingest*.log")
    raise RuntimeError("ingest did not drain the backlog in time")


async def batches_between(r: aioredis.Redis, t0_ms: int, t1_ms: int) -> list[tuple[float, ...]]:
    out = []
    for raw in await r.lrange("ingest:batches", 0, -1):
        ts, lat, n, lag, stream = raw.decode().split(",")
        if stream == "telemetry" and t0_ms <= int(ts) <= t1_ms:
            out.append((int(ts), float(lat), int(n), float(lag)))
    return out


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return float("nan")
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


async def run_phase(
    name: str,
    r: aioredis.Redis,
    pg: asyncpg.Pool,
    logdir: Path,
    batteries: int,
    seconds: float,
    report_interval: float,
    warmup_s: float,
) -> dict:
    print(
        f"\n== {name}: {batteries} batteries, report every {report_interval:g} s, {seconds:g} s =="
    )
    rows0 = await telemetry_rows(pg)
    sim = spawn(
        [
            "-m",
            "bg.sim.runner",
            "--mode",
            "realtime",
            "--batteries",
            str(batteries),
            "--minutes",
            str(seconds / 60),
            "--report-interval",
            str(report_interval),
        ],
        logdir / f"sim_{name}.log",
    )
    start = time.time()
    max_offset_lag = 0
    while sim.poll() is None:
        await asyncio.sleep(1)
        lag = await offset_lag(r)
        if time.time() - start > warmup_s:
            max_offset_lag = max(max_offset_lag, lag)
        el = time.time() - start
        if int(el) % 30 == 0:
            print(f"  t={el:5.0f}s offset_lag={lag}")
    end = time.time()
    if sim.returncode != 0:
        raise RuntimeError(f"simulator failed; see {logdir / f'sim_{name}.log'}")
    # Let ingest finish the tail before counting rows.
    await asyncio.sleep(3)
    rows1 = await telemetry_rows(pg)

    all_b = sorted(await batches_between(r, int(start * 1000), int((end + 3) * 1000)))
    (logdir / f"batches_{name}.json").write_text(json.dumps(all_b), encoding="utf-8")
    # Steady window starts `warmup_s` after the FIRST batch (not process spawn: the sim
    # spends several seconds building the world before it sends anything). Rate = messages
    # committed after the first window batch / time between first and last window commits.
    b = [x for x in all_b if all_b and x[0] >= all_b[0][0] + warmup_s * 1000]
    window = (b[-1][0] - b[0][0]) / 1000 if len(b) > 1 else 0.0
    msgs = sum(x[2] for x in b[1:])
    lat = [x[1] for x in b]
    lags = [x[3] / 1000 for x in b]
    sim_log = (logdir / f"sim_{name}.log").read_text(encoding="utf-8")
    sim_done = [ln for ln in sim_log.splitlines() if " done " in ln]
    res = {
        "phase": name,
        "batteries": batteries,
        "report_interval_s": report_interval,
        "offered_msgs_per_s": round(batteries / report_interval, 1),
        "duration_s": round(end - start, 1),
        "measured_window_s": round(window, 1),
        "ingested_msgs_in_window": msgs,
        "sustained_msgs_per_s": round(msgs / window, 1) if window > 0 else None,
        "batches": len(b),
        "batch_latency_p50_ms": round(pct(lat, 0.50), 1),
        "batch_latency_p95_ms": round(pct(lat, 0.95), 1),
        "batch_latency_max_ms": round(max(lat), 1) if lat else None,
        "mean_batch_size": round(statistics.mean([x[2] for x in b]), 1) if b else None,
        "time_lag_p95_s": round(pct(lags, 0.95), 3),
        "time_lag_max_s": round(max(lags), 3) if lags else None,
        "offset_lag_max_msgs": max_offset_lag,
        "telemetry_rows_added": rows1 - rows0,
        "sim_summary": sim_done[-1].split(" done ", 1)[1] if sim_done else None,
    }
    for k, v in res.items():
        print(f"  {k}: {v}")
    return res


async def main(a: argparse.Namespace) -> int:
    cfg = settings()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    logdir = project_root() / "data" / "loadcheck" / stamp
    r = aioredis.from_url(cfg.redis_url)
    pg = await asyncpg.create_pool(cfg.pg_dsn, min_size=1, max_size=2)
    await r.delete("ingest:batches")

    workers = [spawn(["-m", "bg.ingest.consumer", "--stream", "all"], logdir / "ingest0.log")]
    for i in range(1, a.workers):
        workers.append(
            spawn(["-m", "bg.ingest.consumer", "--stream", "telemetry"], logdir / f"ingest{i}.log")
        )
    results = []
    try:
        print("draining any backlog...")
        await wait_drained(r)
        results.append(
            await run_phase("sustained", r, pg, logdir, a.batteries, a.minutes * 60, 30, a.warmup)
        )
        if a.burst_seconds > 0:
            await wait_drained(r)
            results.append(
                await run_phase(
                    "burst_3x", r, pg, logdir, a.batteries, a.burst_seconds, 10, min(a.warmup, 15)
                )
            )
    finally:
        for w in workers:
            w.terminate()
        await pg.close()
        await r.aclose()

    sus = results[0]
    verdict = {
        "rate_target_msgs_per_s": TARGET_RATE,
        "lag_target_s": TARGET_LAG_S,
        "sustained_rate_met": (sus["sustained_msgs_per_s"] or 0) >= TARGET_RATE,
        "ingest_kept_up_with_offered_load": (sus["sustained_msgs_per_s"] or 0)
        >= 0.98 * sus["offered_msgs_per_s"],
        "lag_met_sustained": (sus["time_lag_max_s"] or 1e9) < TARGET_LAG_S,
        "lag_met_burst": all((x["time_lag_max_s"] or 1e9) < TARGET_LAG_S for x in results),
    }
    out = {"run_at": stamp, "workers": a.workers, "results": results, "verdict": verdict}
    path = logdir / "results.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("\nverdict:", json.dumps(verdict, indent=2))
    print(f"results written to {path}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--batteries", type=int, default=50_000)
    ap.add_argument("--minutes", type=float, default=10.0)
    ap.add_argument("--burst-seconds", type=float, default=60.0)
    ap.add_argument("--warmup", type=float, default=30.0, help="seconds ignored at phase start")
    ap.add_argument("--workers", type=int, default=1, help="telemetry ingest processes")
    sys.exit(asyncio.run(main(ap.parse_args())))
