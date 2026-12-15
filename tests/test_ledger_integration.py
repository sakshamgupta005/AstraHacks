"""End to end: small sim -> TimescaleDB -> ledger worker -> API.

Needs the compose stack (`make up`) with migration 004. Uses its own id prefix and worker
namespace, writes with the ingest writers (the Kafka leg is covered by test_integration),
and cleans up after itself.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from bg.common.config import load_params, load_sim_config, settings
from bg.common.schemas import BatteryTelemetry, SwapEvent
from tests.test_integration import _stack_up

pytestmark = pytest.mark.integration

N_BATTERIES = 400
HOURS = 6


async def test_sim_ledger_api_end_to_end():
    if not await _stack_up():
        pytest.skip("compose stack not reachable (run `make up`)")
    import asyncpg
    import httpx

    from bg.api.main import app
    from bg.ingest.writers import write_swaps, write_telemetry
    from bg.ledger.worker import LedgerWorker
    from bg.sim.policies.baseline import BaselinePolicy
    from bg.sim.world import World

    cfg, params = load_sim_config(), load_params()
    run = uuid.uuid4().hex[:6].upper()
    pre = f"T{run}"
    # Yesterday 07:30-13:30 IST (hour-aligned like the worker windows): stations open at
    # 08:00, so swaps happen whatever time the test runs
    # (recent enough to stay in uncompressed chunks).
    start = (datetime.now(UTC) - timedelta(days=1)).replace(
        hour=2, minute=0, second=0, microsecond=0
    )
    bad = dict(cfg["bad_actors"], enabled=True)
    w = World(cfg, params, BaselinePolicy(params), start, N_BATTERIES, 11, bad)
    w.battery_ids = [pre + b for b in w.battery_ids]
    w.driver_ids = [pre + d for d in w.driver_ids]
    w.vehicle_ids = [pre + v for v in w.vehicle_ids]
    w.station_ids = [pre + s for s in w.station_ids]

    tel, swaps = [], []
    elapsed, tick, interval = 0.0, 30.0, 300.0
    while elapsed < HOURS * 3600:
        ev = w.step(tick)
        prev, elapsed = elapsed, elapsed + tick
        tel += w.telemetry(w.due_for_report(prev, elapsed, interval))
        swaps += ev.swaps
    end = start + timedelta(hours=HOURS)

    pool = await asyncpg.create_pool(settings().pg_dsn, min_size=1, max_size=4)
    ns = f"it-{run}"
    try:
        from scripts.seed import upsert

        async with pool.acquire() as c:
            await upsert(c, "stations", "station_id", w.station_rows())
            await upsert(c, "drivers", "driver_id", w.driver_rows())
            await upsert(c, "batteries", "battery_id", w.battery_rows())
        await write_telemetry(pool, [BatteryTelemetry.model_validate(t) for t in tel])
        await write_swaps(pool, [SwapEvent.model_validate(s) for s in swaps])

        worker = LedgerWorker(pool, params, ns=ns, n_partitions=3, battery_prefix=pre)
        await worker.ensure_partitions(start)
        stats = await worker.run_once(until=end)
        assert stats["windows"] == 3 * HOURS
        assert stats["telemetry_rows"] >= len(tel)  # windows re-read their lookback

        sql_sum = (
            "SELECT sum(wear_pct), sum(avoidable_pct), count(*) FROM wear_ledger "
            "WHERE battery_id LIKE $1"
        )
        total, avoid, nrows = await pool.fetchrow(sql_sum, pre + "%")
        assert nrows > 0 and total > 0 and 0 < avoid < total

        # Same telemetry through the in-process engine (the proof-run path) agrees.
        from bg.common.weather import Weather
        from bg.ledger.engine import LedgerEngine, telemetry_columns

        eng = LedgerEngine(
            params,
            Weather(params, 5.5).ambient_at,
            w.battery_ids,
            np.array([r["commissioned_at"].timestamp() for r in w.battery_rows()]),
            {d["driver_id"]: d["segment"] for d in w.driver_rows()},
        )
        cap = 2.56 * 1000 / 51.2
        expect = 0.0
        by_ts: dict[str, list] = {}
        end_iso = end.strftime("%Y-%m-%dT%H:%M:%SZ")
        for t in tel:  # the worker's windows are half-open: [start, end)
            if t["ts"] < end_iso:
                by_ts.setdefault(t["ts"], []).append(t)
        for ts in sorted(by_ts):
            expect += eng.process(**telemetry_columns(eng, by_ts[ts]), cap_ah=cap).total.sum()
        assert total == pytest.approx(expect, rel=2e-3)  # DB stores SoC/temp as float32

        # Idempotency: re-running windows and re-running the worker change nothing.
        for pid in range(3):
            await worker.reprocess(pid, start + timedelta(hours=2))
        again = await worker.run_once(until=end)
        assert again["windows"] == stats["windows"]  # no new windows
        assert tuple(await pool.fetchrow(sql_sum, pre + "%")) == pytest.approx(
            (total, avoid, nrows), rel=1e-12
        )

        # Driver ids come from the swap log.
        drivers = await pool.fetchval(
            "SELECT count(DISTINCT driver_id) FROM wear_ledger WHERE battery_id LIKE $1 "
            "AND owner_type = 'driver'",
            pre + "%",
        )
        assert drivers > 0

        # API
        import redis.asyncio as aioredis

        app.state.pg = pool
        app.state.redis = aioredis.from_url(settings().redis_url, decode_responses=True)
        # live shelf state, as the ingest consumer writes it (for /stations/{id}/plan)
        from bg.ingest.writers import RedisLiveWriter

        await RedisLiveWriter(app.state.redis).write(
            [BatteryTelemetry.model_validate(t) for t in tel]
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as cli:
            r = await cli.get("/ledger/summary", params={"days": 1})
            assert r.status_code == 200, r.text
            js = r.json()
            assert set(js["by_owner"]) >= {"environment", "shop", "policy"}
            assert abs(sum(v["share"] for v in js["by_bucket"].values()) - 1) < 1e-3

            b0 = w.battery_ids[-1]  # a shelf pack at the start
            r = await cli.get(f"/ledger/batteries/{b0}", params={"days": 1})
            assert r.status_code == 200, r.text
            assert r.json()["total"]["wear_pct"] > 0

            d = await pool.fetchval(
                "SELECT driver_id FROM wear_ledger WHERE battery_id LIKE $1 AND km > 0 "
                "AND driver_id IS NOT NULL LIMIT 1",
                pre + "%",
            )
            r = await cli.get(f"/scores/drivers/{d}", params={"days": 1})
            assert r.status_code == 200, r.text
            assert r.json()["km"] > 0 and r.json()["coins"] >= 0

            s0 = w.station_ids[0]
            r = await cli.get(f"/scores/stations/{s0}", params={"days": 1})
            assert r.status_code == 200, r.text
            zone = r.json()["zone"]
            r = await cli.get("/stations/leaderboard", params={"zone": zone, "days": 1})
            assert r.status_code == 200 and r.json()["stations"], r.text
            r = await cli.get("/rm/visit-list", params={"zone": zone, "n": 3, "days": 1})
            assert r.status_code == 200 and len(r.json()["zones"][zone]) <= 3
            # Day 3: forecast, per-pack plan, experiments
            r = await cli.get(f"/forecast/stations/{s0}")
            assert r.status_code == 200, r.text
            fc = r.json()
            assert fc["swaps_p90"] >= fc["swaps_p50"] >= 0
            r = await cli.get(f"/stations/{s0}/plan")
            assert r.status_code == 200, r.text
            pl = r.json()
            assert pl["packs"] and all(p["action"] and p["reason"] for p in pl["packs"])
            assert (await cli.get("/forecast/stations/NOPE")).status_code == 404
            await pool.execute(
                "INSERT INTO experiments (experiment_id, name, payload) "
                "VALUES ($1, 'test', '{\"ok\": 1}'::jsonb)",
                pre,
            )
            r = await cli.get("/experiments/latest")
            assert r.status_code == 200 and r.json()["experiment_id"] == pre, r.text
            assert (await cli.get("/scores/drivers/NOPE", params={"days": 1})).status_code == 404
            assert (await cli.get("/ledger/batteries/NOPE")).status_code == 404

            # Day 4: /v1 views with role keys
            from bg.api.auth import demo_password, issue_token
            from bg.loyalty import service as loy

            drv, other_drv = w.driver_ids[0], w.driver_ids[1]
            s_other = next(x for x in w.station_ids if x != s0)
            # per-identity login: each driver / shop has its own password and token
            r = await cli.post("/v1/auth/login", json={"user": drv, "password": "wrong"})
            assert r.status_code == 401
            r = await cli.post("/v1/auth/login", json={"user": drv, "password": demo_password(drv)})
            assert r.status_code == 200 and r.json()["subject"] == drv
            H = {
                "company": {"X-API-Key": "demo-company"},
                "shop": {"X-API-Key": issue_token("shop", s0)},
                "driver": {"X-API-Key": r.json()["token"]},
            }
            # a driver can't read or act as another driver; a shop can't see another station
            r = await cli.get(f"/v1/driver/{other_drv}", headers=H["driver"])
            assert r.status_code == 403
            r = await cli.post(
                f"/v1/driver/{other_drv}/redeem", headers=H["driver"], json={"offer_id": "x"}
            )
            assert r.status_code == 403
            r = await cli.get(f"/v1/driver/{other_drv}/coins", headers=H["driver"])
            assert r.status_code == 403
            r = await cli.get(f"/v1/shop/stations/{s_other}", headers=H["shop"])
            assert r.status_code == 403
            forged = H["driver"]["X-API-Key"][:-2] + "00"
            r = await cli.get(f"/v1/driver/{drv}", headers={"X-API-Key": forged})
            assert r.status_code == 401
            assert (await cli.get(f"/v1/shop/stations/{s0}")).status_code == 401
            r = await cli.get(f"/v1/shop/stations/{s0}", headers=H["driver"])
            assert r.status_code == 403
            r = await cli.get(f"/v1/shop/stations/{s0}", headers=H["shop"])
            assert r.status_code == 200, r.text
            sv = r.json()
            assert sv["slots"] and all(x["colour"] and x["next"]["reason"] for x in sv["slots"])
            assert len({x["slot"] for x in sv["slots"]}) == len(sv["slots"])
            assert len(sv["arrivals_next_4h"]) == 4 and sv["hand_over"]["text"]
            r2 = await cli.get(f"/v1/shop/stations/{s0}", headers=H["shop"])
            same = {x["battery_id"]: x["slot"] for x in r2.json()["slots"]}
            assert same == {x["battery_id"]: x["slot"] for x in sv["slots"]}  # stable slots

            r = await cli.get(f"/v1/driver/{drv}", headers=H["driver"])
            assert r.status_code == 200, r.text
            assert r.json()["nearby_stations"]
            now = await loy.clock(pool)
            t_exp = now + timedelta(minutes=30)
            r = await cli.post(
                f"/v1/driver/{drv}/intents",
                headers=H["driver"],
                json={"station_id": s0, "expected_at": t_exp.isoformat()},
            )
            assert r.status_code == 201 and r.json()["coins_eligible"], r.text
            iid = r.json()["intent_id"]
            await pool.execute(  # the driver turns up at s0 five minutes late
                "INSERT INTO swaps VALUES ($1, $2, $3, $4, 'x', 20, 30, 'y', 100, 1)",
                f"{pre}SW-intent",
                t_exp + timedelta(minutes=5),
                s0,
                drv,
            )
            got = await loy.settle_intents(pool, t_exp + timedelta(minutes=30))
            assert got["kept"] >= 1
            assert (
                await pool.fetchval("SELECT status FROM intents WHERE intent_id=$1", iid) == "kept"
            )
            assert await loy.settle_intents(pool, t_exp + timedelta(minutes=31)) == {
                "kept": 0,
                "missed": 0,
                "coins": 0,
            }  # settled once
            async with pool.acquire() as c, c.transaction():
                capped = await loy.credit(c, f"{pre}b1", drv, t_exp, 20, "offpeak", "test")
                nxt = await loy.credit(
                    c, f"{pre}b2", drv, t_exp + timedelta(days=1), 15, "offpeak", "test"
                )
                dup = await loy.credit(
                    c, f"{pre}b2", drv, t_exp + timedelta(days=2), 15, "offpeak", "test"
                )
            assert (capped, nxt, dup) == (10, 15, 0)  # daily cap 15; idempotent key
            r = await cli.get(f"/v1/driver/{drv}/coins", headers=H["driver"], params={"limit": 1})
            cj = r.json()
            assert cj["balance"] == 30 and cj["total"] == 3 and len(cj["items"]) == 1
            assert cj["next_offset"] == 1
            r = await cli.get(f"/v1/driver/{drv}/offers", headers=H["driver"])
            off = [o for o in r.json()["offers"] if o["affordable"]]
            assert off, r.text
            hk = {**H["driver"], "Idempotency-Key": f"{pre}k1"}
            body = {"offer_id": off[0]["offer_id"]}
            r1 = await cli.post(f"/v1/driver/{drv}/redeem", headers=hk, json=body)
            r2 = await cli.post(f"/v1/driver/{drv}/redeem", headers=hk, json=body)
            assert r1.status_code == 200 and r2.json()["duplicate"], (r1.text, r2.text)
            assert await loy.balance(pool, drv) == 30 - off[0]["coins"]

            r = await cli.get(
                "/v1/company/stations", headers=H["company"], params={"days": 1, "limit": 2}
            )
            assert r.status_code == 200 and len(r.json()["items"]) <= 2, r.text
            for path in (
                "/v1/company/wear-split",
                "/v1/company/rm-visit-list",
                "/v1/company/savings",
                "/v1/company/loyalty",
            ):
                r = await cli.get(
                    path,
                    headers=H["company"],
                    params={"days": 1} if "wear" in path or "rm" in path else None,
                )
                assert r.status_code == 200, (path, r.text)
            assert r.json()["redemptions"] >= 1
            r = await cli.get(f"/v1/stations/{s0}/plan", headers=H["company"])
            assert r.status_code == 200 and r.json()["mode"] in ("jit", "fallback", "idle")
        keys = [f"station:{x}:shelf" for x in w.station_ids]
        keys += [f"station:{x}:slots" for x in w.station_ids]
        keys += [f"battery:{b}" for b in w.battery_ids]
        await app.state.redis.delete(*keys)
        await app.state.redis.aclose()
    finally:
        async with pool.acquire() as c:
            like = pre + "%"
            # LIKE scans every chunk; older ones are compressed by now (test-only lift)
            await c.execute("SET timescaledb.max_tuples_decompressed_per_dml_transaction = 0")
            await c.execute("DELETE FROM wear_ledger WHERE battery_id LIKE $1", like)
            await c.execute("DELETE FROM ledger_watermark WHERE ns = $1", ns)
            await c.execute("DELETE FROM telemetry WHERE battery_id LIKE $1", like)
            await c.execute("DELETE FROM swaps WHERE station_id LIKE $1", like)
            await c.execute("DELETE FROM intents WHERE driver_id LIKE $1", like)
            await c.execute("DELETE FROM coin_txns WHERE driver_id LIKE $1", like)
            await c.execute("DELETE FROM redemptions WHERE driver_id LIKE $1", like)
            await c.execute("DELETE FROM offers WHERE station_id LIKE $1", like)
            await c.execute("DELETE FROM batteries WHERE battery_id LIKE $1", like)
            await c.execute("DELETE FROM drivers WHERE driver_id LIKE $1", like)
            await c.execute("DELETE FROM experiments WHERE experiment_id = $1", pre)
            await c.execute("DELETE FROM stations WHERE station_id LIKE $1", like)
        await pool.close()
