"""Per-pack actions for one station from live shelf state: what the shop sees.

All planning is `bg.scheduler.core.plan_station` (the code the simulator runs); this module
only builds its input from a shelf snapshot and turns its output into plain-language rows.
"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np

from bg.scheduler.core import SchedulerConfig, StationPlan, StationState, plan_station


def shelf_state(packs: list[dict], n_chargers: int, now: datetime, full_soc: float):
    """packs: dicts with battery_id, soc_pct, state (ON_SHELF / CHARGING / COOLING / ...)."""
    ready = [p for p in packs if p["soc_pct"] >= full_soc and p["state"] != "CHARGING"]
    charging = [p for p in packs if p["state"] == "CHARGING"]
    waiting = [p for p in packs if p not in ready and p not in charging]
    st = StationState(
        now_ts=now.timestamp(),
        n_chargers=n_chargers,
        n_ready=len(ready),
        charging_socs=[float(p["soc_pct"]) for p in charging],
        waiting=[(p["battery_id"], float(p["soc_pct"])) for p in waiting],
    )
    return st, ready, charging, waiting


def station_actions(
    packs: list[dict],
    prof: np.ndarray,
    n_chargers: int,
    now: datetime,
    cfg: SchedulerConfig,
    full_soc: float,
) -> tuple[StationPlan, list[dict]]:
    st, ready, charging, waiting = shelf_state(packs, n_chargers, now, full_soc)
    plan = plan_station(st, prof, cfg)
    start = {k: t for t, k in plan.starts}
    need = int(plan.need[-1]) if plan.need.size else 0
    rows = []
    for p in sorted(ready, key=lambda p: p.get("ready_since", 0)):
        rows.append(_row(p, "HAND_OUT", now, "full; handed out oldest first"))
    for p in charging:
        eta = now.timestamp() + cfg.hours_to_full(p["soc_pct"]) * 3600.0
        rows.append(_row(p, "KEEP_CHARGING", _ts(eta, now), "full at this time"))
    for p in sorted(waiting, key=lambda p: -p["soc_pct"]):
        t = start.get(p["battery_id"])
        if t is None:
            why = (
                f"forecast need {need} packs over {plan.need.size} h is covered; "
                "resting at its returned SoC slows ageing"
            )
            rows.append(_row(p, "HOLD", None, why))
        elif plan.mode == "fallback":
            rows.append(_row(p, "PLUG_IN", now, plan.reason))
        else:
            rows.append(_row(p, "PLUG_IN", _ts(max(t, now.timestamp()), now), plan.reason))
    return plan, rows


def _ts(t: float, now: datetime) -> datetime:
    return datetime.fromtimestamp(t, tz=now.tzinfo or UTC)


def _row(p: dict, action: str, at: datetime | None, reason: str) -> dict:
    return {
        "battery_id": p["battery_id"],
        "soc_pct": p["soc_pct"],
        "state": p["state"],
        "action": action,
        "at": at.isoformat() if at else None,
        "reason": reason,
    }
