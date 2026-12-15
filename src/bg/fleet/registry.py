"""Fleet registry at runtime: the company commissions, retires or moves packs.

The API never touches the running simulator's memory. It validates the request and
pushes a command on the Redis list `fleet:commands`; the sim service (the one writer of
the world) applies it on its next tick, then `persist` writes the resulting fleet events
and battery rows to Postgres. New packs then report telemetry like any other (live map,
shelves, scheduler) and the ledger picks them up when its registry reloads. Retired packs
send one last RETIRED reading (dropped from every live view) and keep their history.
"""

from __future__ import annotations

import json
from typing import Any

COMMANDS = "fleet:commands"

# Battery-id namespaces: seeded fleet BAT000123; packs added through the API BATA000001;
# packs the simulator adds itself BATS000001; foreign feeds FX... Letters sort after
# digits, so every new id lands in the ledger's open-ended last partition.
API_PREFIX, SIM_PREFIX = "BATA", "BATS"
NEXT_ID = "fleet:next_api_id"


async def allocate(redis: Any, top_in_db: str | None, count: int) -> list[str]:
    """`count` unique API ids. Redis INCRBY is atomic, so concurrent requests never share
    one; after a Redis wipe the counter restarts above the highest id in Postgres."""
    base = int(top_in_db[len(API_PREFIX) :]) if top_in_db else 0
    await redis.set(NEXT_ID, base, nx=True)
    end = int(await redis.incrby(NEXT_ID, count))
    if end - count < base:  # counter behind the DB (lost Redis state): jump past it
        end = int(await redis.incrby(NEXT_ID, base - (end - count)))
    return [f"{API_PREFIX}{i:06d}" for i in range(end - count + 1, end + 1)]


async def push(redis: Any, cmd: dict[str, Any]) -> None:
    await redis.rpush(COMMANDS, json.dumps(cmd))


async def drain(redis: Any, world: Any) -> list[dict[str, Any]]:
    """Apply every queued command to the world. Returns what happened to each."""
    from bg.sim import fleet

    out = []
    while (raw := await redis.lpop(COMMANDS)) is not None:
        out.append(apply(world, json.loads(raw), fleet))
    return out


def apply(world: Any, cmd: dict[str, Any], fleet: Any) -> dict[str, Any]:
    stn = {s: i for i, s in enumerate(world.station_ids)}
    bat = {b: i for i, b in enumerate(world.battery_ids)}
    kind = cmd["kind"]
    if kind == "commission":
        new = fleet.commission(
            world,
            stn[cmd["station_id"]],
            len(cmd["battery_ids"]),
            cmd["battery_ids"],
            reason="company",
        )
        return {"kind": kind, "added": len(new)}
    b = bat.get(cmd["battery_id"])
    if b is None:
        return {"kind": kind, "result": "unknown battery"}
    if kind == "retire":
        return {"kind": kind, "result": fleet.retire(world, b, cmd.get("reason") or "company")}
    if kind == "move":
        return {"kind": kind, "result": fleet.move(world, b, stn[cmd["station_id"]])}
    return {"kind": kind, "result": "unknown command"}


async def persist(pool: Any, world: Any) -> int:
    """Write the world's new fleet events (and their battery rows) to Postgres."""
    ev, world.fleet_events = world.fleet_events, []
    if not ev:
        return 0
    bat = {b: i for i, b in enumerate(world.battery_ids)}
    async with pool.acquire() as c, c.transaction():
        await c.executemany(
            "INSERT INTO fleet_events (ts, kind, battery_id, station_id, reason) "
            "VALUES ($1, $2, $3, $4, $5)",
            [(e["ts"], e["kind"], e["battery_id"], e["station_id"], e["reason"]) for e in ev],
        )
        new = [e for e in ev if e["kind"] == "commission"]
        await c.executemany(
            "INSERT INTO batteries (battery_id, chemistry, nominal_kwh, commissioned_at, "
            "initial_soh_pct) VALUES ($1, 'LFP', $2, $3, $4) ON CONFLICT DO NOTHING",
            [
                (
                    e["battery_id"],
                    world.spec.nominal_kwh,
                    e["ts"],
                    float(world.initial_soh[bat[e["battery_id"]]]),
                )
                for e in new
            ],
        )
        await c.executemany(
            "UPDATE batteries SET status = 'RETIRED', retired_at = $2, retire_reason = $3 "
            "WHERE battery_id = $1",
            [(e["battery_id"], e["ts"], e["reason"]) for e in ev if e["kind"] == "retire"],
        )
        await c.executemany(
            "UPDATE batteries SET status = 'PULL_FOR_SERVICE', retire_reason = $2 "
            "WHERE battery_id = $1",
            [(e["battery_id"], e["reason"]) for e in ev if e["kind"] == "flag"],
        )
    return len(ev)
