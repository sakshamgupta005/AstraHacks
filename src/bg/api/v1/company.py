"""Company view: stations by avoidable wear, RM visit list, fleet wear split, savings,
loyalty metrics and the capacity advisor."""

from __future__ import annotations

import json
import re
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException, Query, Request

from bg.api.auth import require
from bg.api.routes import ledger as L
from bg.api.v1.common import Page, page
from bg.common.config import load_params, project_root
from bg.ledger.scores import ScoreParams
from bg.loyalty import service as loy

router = APIRouter(prefix="/v1/company", tags=["v1: company"], dependencies=[require("company")])


@router.get("/stations", summary="Stations by INR of avoidable wear per swap")
async def stations(
    request: Request,
    p: Page,
    zone: str | None = None,
    days: int = Query(7, ge=1, le=60),
) -> dict[str, Any]:
    lb = await L.leaderboard(request, zone, days)
    return {"period": lb["period"], "zone": zone} | page(lb["stations"], p)


@router.get("/rm-visit-list", summary="Where a regional manager should go first")
async def rm_visit_list(
    request: Request,
    zone: str | None = None,
    n: int = Query(5, ge=1, le=50),
    days: int = Query(7, ge=1, le=60),
) -> dict[str, Any]:
    return await L.rm_visit_list(request, zone, n, days)


@router.get("/wear-split", summary="Fleet wear by owner and bucket")
async def wear_split(request: Request, days: int = Query(7, ge=1, le=365)) -> dict[str, Any]:
    return await L.ledger_summary(request, days)


def savings_inputs() -> dict[str, Any]:
    text = (project_root() / "docs" / "savings.md").read_text(encoding="utf-8")
    m = re.search(r"## Inputs for the company view.*?```yaml\n(.*?)```", text, re.S)
    if not m:
        raise HTTPException(500, "docs/savings.md has no inputs block")
    return yaml.safe_load(m.group(1))


@router.get("/savings", summary="Savings summary (inputs read from docs/savings.md)")
async def savings() -> dict[str, Any]:
    s = savings_inputs()
    sp = ScoreParams.from_params(load_params())  # the single pack-cost parameter
    saved = float(sp.rupees(s["ledger_fade_pct_baseline"] - s["ledger_fade_pct_scheduler"]))
    per_pack_day = saved / (s["model_packs"] * s["model_days"])
    return {
        "inputs": s | {"pack_cost_rupees": sp.pack_cost},
        "ledger_saving_rupees_per_pack_per_year": round(per_pack_day * 365, 1),
        "fleet_saving_rupees_per_year": round(per_pack_day * 365 * s["fleet_packs"], -5),
        "truth_wear_reduction": s["truth_wear_reduction"],
        "caveat": "simulation model, not field data; linear scaling to the fleet is an "
        "assumption; pack cost is an assumption (params ledger.money.pack_cost_rupees)",
    }


@router.get("/loyalty", summary="Loyalty loop metrics")
async def loyalty(request: Request) -> dict[str, Any]:
    out = await loy.metrics(request.app.state.pg)
    exp = await _experiment(request, "loyalty_sweep")
    return out | {"simulated_sweep": exp}


async def _experiment(request: Request, name: str) -> dict[str, Any] | None:
    row = await request.app.state.pg.fetchrow(
        "SELECT created_at, payload FROM experiments WHERE name = $1 "
        "ORDER BY created_at DESC LIMIT 1",
        name,
    )
    if row is None:
        return None
    pl = row["payload"]
    return {
        "created_at": row["created_at"].isoformat(),
        "results": json.loads(pl) if isinstance(pl, str) else pl,
    }


@router.get("/capacity", summary="Capacity advisor: +chargers or +packs per station")
async def capacity(request: Request, p: Page) -> dict[str, Any]:
    exp = await _experiment(request, "capacity_advisor")
    if exp is None:
        raise HTTPException(404, "no capacity advice published (scripts/capacity_advisor.py)")
    recs = exp["results"].get("stations", [])
    return {"created_at": exp["created_at"], "method": exp["results"].get("method")} | page(recs, p)
