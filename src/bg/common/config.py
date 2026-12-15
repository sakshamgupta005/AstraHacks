"""Configuration loading.

- `config/sim.yaml`: world size, modes, seeds (plain nested values).
- `config/params.yaml`: physical/behaviour parameters; every leaf is {value, unit, source}.
- Environment (optionally from `.env`): connection strings and ingest tuning.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt


def project_root() -> Path:
    """Repo root: $BG_ROOT if set, else three levels above this file's package."""
    env = os.environ.get("BG_ROOT")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3]


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from `.env` into os.environ without overriding real env vars."""
    path = project_root() / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


@dataclass(frozen=True)
class Settings:
    kafka_bootstrap: str
    pg_dsn: str
    redis_url: str
    ingest_batch_max: int
    ingest_batch_ms: int
    log_level: str


@cache
def settings() -> Settings:
    _load_dotenv()
    env = os.environ
    return Settings(
        kafka_bootstrap=env.get("KAFKA_BOOTSTRAP", "localhost:19092"),
        pg_dsn=env.get("PG_DSN", "postgresql://bg:bg@localhost:5432/bg"),
        redis_url=env.get("REDIS_URL", "redis://localhost:6379/0"),
        ingest_batch_max=int(env.get("INGEST_BATCH_MAX", "5000")),
        ingest_batch_ms=int(env.get("INGEST_BATCH_MS", "500")),
        log_level=env.get("LOG_LEVEL", "INFO"),
    )


def _read_yaml(name: str) -> dict[str, Any]:
    with open(project_root() / "config" / name, encoding="utf-8") as f:
        return yaml.safe_load(f)


class _Bbox(BaseModel):
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float


class _World(BaseModel):
    model_config = ConfigDict(extra="allow")
    n_batteries: int
    drivers_per_battery: float
    stations_per_battery: float
    bbox: _Bbox
    timezone_offset_hours: float


class _Mode(BaseModel):
    model_config = ConfigDict(extra="allow")
    tick_s: float
    report_interval_s: float


class _BadActors(BaseModel):
    enabled: bool
    driver_fraction: float
    driver_swap_soc_pct: float
    driver_load_factor: float
    shop_fraction: float
    shop_extra_shelf_offset_c: float


class SimConfig(BaseModel):
    """Typed sim.yaml: floats stay floats (an override of 0.3 can never become 0)."""

    model_config = ConfigDict(extra="allow")
    seed: int
    world: _World
    modes: dict[str, _Mode]
    bad_actors: _BadActors


def validate_sim_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalise types in place-equivalent form (returns a plain dict)."""
    return SimConfig.model_validate(cfg).model_dump()


@cache
def load_sim_config() -> dict[str, Any]:
    return validate_sim_config(_read_yaml("sim.yaml"))


def is_param_leaf(node: Any) -> bool:
    return isinstance(node, dict) and "value" in node and "source" in node


# Units whose values are counts or switches: these may be ints. Every other numeric
# parameter is a float, whatever the YAML literal looks like ("0" for a fraction is 0.0).
INT_UNITS = {
    "cells",
    "members",
    "packs per station",
    "0/1",
    "coins",
    "cycles",
    "-",
    "days",
    "h",
    "min",
    "h (local time)",
    "h (IST)",
    "coins per honoured intent",
    "coins per off-peak swap",
    "coins per gentle day",
    "coins per driver per day",
}


class ParamLeaf(BaseModel):
    """One params.yaml leaf: a typed value, a unit and a non-empty source."""

    model_config = ConfigDict(extra="allow")
    value: StrictBool | StrictInt | StrictFloat | str | list[Any] | dict[str, Any] | None
    unit: str | None = None
    source: str = Field(min_length=1)

    def typed(self) -> ParamLeaf:
        v = self.value
        if isinstance(v, int) and not isinstance(v, bool) and self.unit not in INT_UNITS:
            return self.model_copy(update={"value": float(v)})
        return self


def coerce_override(leaf: dict[str, Any], raw: str | float) -> Any:
    """Typed override: floats stay floats; an int (count) parameter refuses a non-integral
    value instead of truncating it."""
    f = float(raw)
    old = leaf["value"]
    if isinstance(old, bool):
        if f not in (0.0, 1.0):
            raise ValueError(f"boolean parameter needs 0 or 1, got {raw}")
        return bool(f)
    if isinstance(old, int):
        if not f.is_integer():
            raise ValueError(f"count parameter ({leaf.get('unit')}) needs an integer, got {raw}")
        return int(f)
    return f


def _typed_tree(node: Any) -> Any:
    if is_param_leaf(node):
        leaf = ParamLeaf.model_validate(node).typed()
        return node | {"value": leaf.value}
    if isinstance(node, dict):
        return {k: _typed_tree(v) for k, v in node.items()}
    return node


class Params:
    """Read-only access to params.yaml by dotted path, e.g. `p("aging.cycle.k_pct_per_fec")`."""

    def __init__(self, tree: dict[str, Any]):
        self.tree = tree

    def leaf(self, path: str) -> dict[str, Any]:
        node: Any = self.tree
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KeyError(f"unknown param: {path}")
            node = node[part]
        if not is_param_leaf(node):
            raise KeyError(f"{path} is a group, not a parameter")
        return node

    def __call__(self, path: str) -> Any:
        return self.leaf(path)["value"]

    def override(self, path: str, raw: str | float) -> Any:
        leaf = self.leaf(path)
        leaf["value"] = coerce_override(leaf, raw)
        return leaf["value"]

    def leaves(self) -> list[tuple[str, dict[str, Any]]]:
        """All (dotted_path, leaf) pairs; used by the honesty test."""
        out: list[tuple[str, dict[str, Any]]] = []

        def walk(node: Any, prefix: str) -> None:
            if is_param_leaf(node):
                out.append((prefix, node))
            elif isinstance(node, dict):
                for k, v in node.items():
                    walk(v, f"{prefix}.{k}" if prefix else k)
            else:
                out.append((prefix, {"bad": node}))

        walk(self.tree, "")
        return out


@cache
def load_params() -> Params:
    return Params(_typed_tree(_read_yaml("params.yaml")))
