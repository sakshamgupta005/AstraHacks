"""Three live-map viewers on /v1/live/ws: payload size, build time, latency, API CPU.

    python scripts/ws_bench.py [--ws ws://localhost:8000] [--seconds 60] [--container bg-demo-api-1]

Viewer 1 stays at city level, viewer 2 at the busiest district, viewer 3 at station level.
Latency = receive time - `sent_at` (same host clock). API CPU from `docker stats`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import statistics as stat
import subprocess
import time
import zlib

import websockets


def pct(v: list[float], q: float) -> float:
    v = sorted(v)
    return round(v[min(len(v) - 1, int(q * len(v)))], 1) if v else float("nan")


async def viewer(url: str, sub: dict, seconds: float, out: dict) -> None:
    sizes, zsizes, build, lat = [], [], [], []
    async with websockets.connect(url, max_size=2**25) as ws:
        ext = ws.response.headers.get("Sec-WebSocket-Extensions", "")
        out["permessage_deflate"] = "permessage-deflate" in ext
        await ws.send(json.dumps(sub))
        await ws.recv()  # first frame may be for the default subscription
        t0 = time.monotonic()
        while time.monotonic() - t0 < seconds:
            raw = await ws.recv()
            now = time.time()
            m = json.loads(raw)
            if m.get("type") != "frame":
                out["error"] = m
                return
            sizes.append(len(raw))
            zsizes.append(len(zlib.compress(raw.encode(), 6)))  # ~ deflated size on the wire
            build.append(m["build_ms"])
            lat.append((now - m["sent_at"]) * 1000)
            b = m.get("batteries") or []
            out["points"] = len(b["id"]) if isinstance(b, dict) else len(b)  # compact: delta rows
            out["sampled"], out["total"] = m.get("sampled"), m.get("total")
            out["data_mode"] = m.get("data_mode")
    out |= {
        "frames": len(sizes),
        "kb_median": round(stat.median(sizes) / 1024, 1),
        "kb_max": round(max(sizes) / 1024, 1),
        "kb_deflated_median": round(stat.median(zsizes) / 1024, 1),
        "kb_deflated_max": round(max(zsizes) / 1024, 1),
        "build_ms_p50": pct(build, 0.5),
        "build_ms_p95": pct(build, 0.95),
        "latency_ms_p50": pct(lat, 0.5),
        "latency_ms_p95": pct(lat, 0.95),
    }


def cpu(container: str) -> float | None:
    if shutil.which("docker") is None:  # running inside a container: sample CPU from the host
        return None
    o = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}", container],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    return float(o.rstrip("%")) if o else None


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ws", default="ws://localhost:8000")
    ap.add_argument("--key", default="demo-company")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--district", default=None, help="default: the district with most packs")
    ap.add_argument("--station", default="STN0012")
    ap.add_argument("--container", default="bg-demo-api-1")
    a = ap.parse_args()
    url = f"{a.ws}/v1/live/ws?api_key={a.key}&interval=1.5"
    district = a.district
    if district is None:
        async with websockets.connect(url, max_size=2**25) as ws:
            m = json.loads(await ws.recv())
        ds = m.get("districts", [])
        district = max(ds, key=lambda d: d.get("vehicles", 0))["name"] if ds else "SZ05"
    subs = [
        {"level": "city"},
        {"level": "district", "district": district},
        {"level": "station", "station_id": a.station},
    ]
    outs = [{"sub": s} for s in subs]
    cpus = []

    async def sample_cpu():
        while True:
            c = await asyncio.to_thread(cpu, a.container)
            if c is not None:
                cpus.append(c)
            await asyncio.sleep(5)

    idle = await asyncio.to_thread(cpu, a.container)
    t = asyncio.create_task(sample_cpu())
    await asyncio.gather(*(viewer(url, s, a.seconds, o) for s, o in zip(subs, outs, strict=True)))
    t.cancel()
    res = {
        "viewers": outs,
        "api_cpu_pct_idle": idle,
        "api_cpu_pct_median": stat.median(cpus) if cpus else None,
        "api_cpu_pct_max": max(cpus) if cpus else None,
    }
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
