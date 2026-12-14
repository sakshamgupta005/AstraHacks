"""Per-pack plan for one station: each pack's next action, when, and why.

The same rules as the just-in-time scheduler (ADR 006), as a pure function the API can
call on live station state:

- full packs: hand out, oldest first;
- packs charging: keep charging (ETA to full), or, at a closed station, pause unless the
  pack is needed for opening;
- waiting packs while open: plug in the highest-SoC ones up to the forecast need
  (P90 of the next hours + spare packs), hold the rest at their returned SoC;
- waiting packs while closed: start times planned backwards from opening so the packs
  the morning needs are full `jit_margin_min` before it; the rest wait.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np

from bg.common.config import Params
from bg.sim.policies.scheduler import backward_fill, hours_to_full_table


def plan_station(
    packs: list[dict],
    need: int,
    need_at_opening: int,
    n_chargers: int,
    now: datetime,
    local_h: float,
    open_h: float,
    close_h: float,
    params: Params,
) -> list[dict]:
    """packs: dicts with battery_id, soc_pct, state (ON_SHELF / CHARGING / COOLING).
    Returns one entry per pack: battery_id, soc_pct, action, at (ISO time), reason."""
    full = float(params("charging.full_soc_pct"))
    c_rate = float(params("charging.default_c_rate"))
    target = float(params("charging.baseline_target_soc_pct"))
    margin_h = float(params("scheduler.jit_margin_min")) / 60.0
    hours_from = hours_to_full_table(params, c_rate, target)

    def eta(soc: float) -> datetime:
        h = float(hours_from[int(np.clip(round(soc * 10), 0, 1000))])
        return now + timedelta(hours=h)

    is_open = open_h <= local_h < close_h
    opening = now + timedelta(hours=(open_h - local_h) % 24.0)
    ready = [p for p in packs if p["soc_pct"] >= full and p["state"] != "CHARGING"]
    charging = [p for p in packs if p["state"] == "CHARGING"]
    waiting = sorted(
        (p for p in packs if p not in ready and p not in charging), key=lambda p: -p["soc_pct"]
    )
    out = []
    for p in ready:
        out.append(_row(p, "HAND_OUT", now, "full; handed out oldest first"))

    if is_open:
        for p in charging:
            out.append(_row(p, "KEEP_CHARGING", eta(p["soc_pct"]), "full at this time"))
        room = min(max(need - len(ready) - len(charging), 0), max(n_chargers - len(charging), 0))
        for i, p in enumerate(waiting):
            if i < room:
                why = f"needed: forecast {need} packs (P90 + spare) in the next hours"
                out.append(_row(p, "PLUG_IN", now, why))
            else:
                why = (
                    f"forecast need {need} covered by {len(ready)} full + "
                    f"{len(charging)} charging; resting at returned SoC slows ageing"
                )
                out.append(_row(p, "HOLD", None, why))
        return out

    # Closed: plan for opening.
    want = max(need_at_opening - len(ready), 0)
    plan = (charging + waiting)[:want]
    ready_by = (opening - timedelta(hours=margin_h)).timestamp()
    starts = backward_fill(
        [p["soc_pct"] for p in plan], max(n_chargers, 1), ready_by, now.timestamp(), hours_from
    )
    for p, t in zip(plan, starts, strict=True):
        at = datetime.fromtimestamp(t, tz=now.tzinfo)
        why = f"full {margin_h * 60:.0f} min before opening at {opening:%H:%M} UTC"
        if p["state"] == "CHARGING" and at <= now:
            out.append(_row(p, "KEEP_CHARGING", eta(p["soc_pct"]), why))
        elif p["state"] == "CHARGING":
            out.append(_row(p, "PAUSE", now, f"resume at {at:%H:%M} UTC; " + why))
        else:
            out.append(_row(p, "PLUG_IN", at, why))
    for p in (charging + waiting)[want:]:
        why = f"not needed for opening (forecast {need_at_opening} packs); stays at its SoC"
        out.append(_row(p, "PAUSE" if p["state"] == "CHARGING" else "HOLD", now, why))
    return out


def _row(p: dict, action: str, at: datetime | None, reason: str) -> dict:
    return {
        "battery_id": p["battery_id"],
        "soc_pct": p["soc_pct"],
        "state": p["state"],
        "action": action,
        "at": at.isoformat() if at else None,
        "reason": reason,
    }
