"""Pluggable data sources (simulator, replay_file, external_producer) and the field-mapping
layer for foreign feeds. Registry: config/source_mapping.yaml. Active set: Redis
`sources:active`, switched at runtime through /v1/sources."""

from __future__ import annotations

from functools import cache
from typing import Any

import yaml

from bg.common.config import project_root

ACTIVE_KEY = "sources:active"
MODE_RANK = {"simulated": 0, "replay": 1, "external": 2}


@cache
def registry() -> dict[str, dict[str, Any]]:
    path = project_root() / "config" / "source_mapping.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["sources"]


async def active(r) -> set[str]:
    """Active sources; the registry defaults until someone switches one."""
    if not await r.exists(ACTIVE_KEY + ":init"):
        defaults = [n for n, s in registry().items() if s.get("default_active")]
        pipe = r.pipeline(transaction=True)
        if defaults:
            pipe.sadd(ACTIVE_KEY, *defaults)
        pipe.set(ACTIVE_KEY + ":init", 1)
        await pipe.execute()
    return {m.decode() if isinstance(m, bytes) else m for m in await r.smembers(ACTIVE_KEY)}


def data_mode(active_names: set[str]) -> str:
    """The label every live payload carries: the 'most real' active source wins."""
    modes = [registry()[n]["data_mode"] for n in active_names if n in registry()]
    return max(modes, key=MODE_RANK.__getitem__) if modes else "simulated"


def _get(d: dict, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(d, dict) or part not in d:
            return None
        d = d[part]
    return d


def map_record(raw: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Map one foreign reading onto our telemetry contract (names, units, codes)."""
    out: dict[str, Any] = dict(spec.get("defaults", {}))
    for ours, rule in (spec.get("fields") or {}).items():
        v = _get(raw, rule["from"])
        if v is None:
            continue
        if "map" in rule:
            v = rule["map"].get(v, v)
        if "scale" in rule or "offset" in rule:
            v = float(v) * float(rule.get("scale", 1)) + float(rule.get("offset", 0))
        out[ours] = v
    if out.get("state") != "ON_VEHICLE":  # contract: position only on a vehicle
        out.pop("lat", None)
        out.pop("lon", None)
        out.pop("vehicle_id", None)
    return out
