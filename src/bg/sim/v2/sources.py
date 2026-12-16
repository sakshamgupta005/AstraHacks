"""config/sources.yaml: every behavioural parameter with its value, unit and source."""

from __future__ import annotations

from functools import cache
from typing import Any

import yaml

from bg.common.config import project_root


@cache
def registry() -> dict[str, dict[str, Any]]:
    raw = yaml.safe_load((project_root() / "config" / "sources.yaml").read_text(encoding="utf-8"))
    return {f"{g}.{k}": e for g, items in raw.items() for k, e in items.items()}


def S(key: str) -> float:
    """Value of `group.name` in config/sources.yaml."""
    return float(registry()[key]["value"])


def counts() -> dict[str, int]:
    r = registry().values()
    return {
        "total": len(r),
        "sourced": sum(1 for e in r if e.get("source_url") and not e.get("assumption")),
        "assumed": sum(1 for e in r if e.get("assumption")),
    }
