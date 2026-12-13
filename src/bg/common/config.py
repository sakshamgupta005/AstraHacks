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


@cache
def load_sim_config() -> dict[str, Any]:
    return _read_yaml("sim.yaml")


def is_param_leaf(node: Any) -> bool:
    return isinstance(node, dict) and "value" in node and "source" in node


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
    return Params(_read_yaml("params.yaml"))
