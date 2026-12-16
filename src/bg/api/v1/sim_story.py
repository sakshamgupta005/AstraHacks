"""Simulation-only: a bot's story log (why it did what it did). Marked `sim_only`.

Reads the Parquet story written by Simulation v2 runs (data/sim_v2/<run>/story.parquet).
Guardian code must never call this (tests/test_hidden_truth.py): it exposes hidden truth.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from bg.api.auth import require
from bg.common.config import project_root

router = APIRouter(prefix="/v1/sim", tags=["sim_only"], dependencies=[require("company")])


def _latest() -> Path | None:
    root = project_root() / "data" / "sim_v2"
    runs = sorted(root.glob("*/story.parquet"), key=lambda p: p.stat().st_mtime)
    return runs[-1] if runs else None


@router.get("/bots/{bot_id}/story", summary="sim_only: one bot's story log")
def bot_story(
    bot_id: str,
    day: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    run: str | None = Query(None, pattern=r"^[A-Za-z0-9_.-]+$"),
) -> dict:
    from bg.sim.v2.story import read_story

    path = (project_root() / "data" / "sim_v2" / run / "story.parquet") if run else _latest()
    if path is None or not path.exists() or run in (".", ".."):
        raise HTTPException(404, "no simulation story found")
    rows = read_story(path, bot_id, day)
    return {"sim_only": True, "run": path.parent.name, "bot_id": bot_id, "day": day, "events": rows}
