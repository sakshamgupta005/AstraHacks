"""Rush-hour partial-pack offer: one rule for the simulator and the shop/driver views.

Offered only when the station has no full pack: the highest-SoC pack at or above
`partial_offer.min_soc_pct` that is not due a calibration charge (LFP: a pack must reach
100 % at least once every K cycles). The driver chooses: take it now (+ coins, billed
pro-rata by energy — an assumption, Battery Smart's pricing is unconfirmed) or wait for
the first charging pack to be full. Never the default, never a way around the buffer: the
scheduler's plan ignores it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bg.common.config import Params


@dataclass(frozen=True)
class OfferParams:
    enabled: bool
    min_soc: float
    coins: int
    accept_base: float
    rickshaw_bonus: float
    slope: float
    wait_max_min: float
    calib_k: int
    full_soc: float

    @classmethod
    def from_params(cls, p: Params) -> OfferParams:
        f = "partial_offer."
        return cls(
            enabled=bool(p(f + "enabled")),
            min_soc=float(p(f + "min_soc_pct")),
            coins=int(p(f + "coins")),
            accept_base=float(p(f + "accept_base")),
            rickshaw_bonus=float(p(f + "accept_rickshaw_bonus")),
            slope=float(p(f + "accept_slope")),
            wait_max_min=float(p(f + "wait_max_min")),
            calib_k=int(p(f + "calibration_every_cycles")),
            full_soc=float(p("charging.full_soc_pct")),
        )


def partial_offer(
    packs: list[dict[str, Any]], op: OfferParams, hours_to_full: Callable[[float], float]
) -> dict[str, Any] | None:
    """packs: dicts with key, soc, state ("CHARGING" or other), cycles_since_full.
    Returns {key, soc, wait_min} or None (a full pack exists, or nothing >= min SoC)."""
    if any(p["soc"] >= op.full_soc and p["state"] != "CHARGING" for p in packs):
        return None
    cands = [
        p for p in packs if p["soc"] >= op.min_soc and p.get("cycles_since_full", 0) < op.calib_k
    ]
    if not cands:
        return None
    best = max(cands, key=lambda p: p["soc"])
    charging = [p for p in packs if p["state"] == "CHARGING"]
    wait_h = min(hours_to_full(p["soc"]) for p in charging) if charging else None
    return {
        "key": best["key"],
        "soc": round(float(best["soc"]), 1),
        "wait_min": None if wait_h is None else round(wait_h * 60.0, 1),
    }


def accept_prob(
    offer_soc: float, threshold_soc: float, need_pct: float, rickshaw: bool, op: OfferParams
) -> float:
    """Driver acceptance: higher when the offered pack covers the rest of the shift with
    room to spare, and for e-rickshaws (short urban routes)."""
    usable = max(offer_soc - threshold_soc, 0.0)
    surplus = usable / max(need_pct, 1e-6) - 1.0
    p = op.accept_base + op.slope * surplus + (op.rickshaw_bonus if rickshaw else 0.0)
    return float(min(max(p, 0.0), 1.0))


def prorata_fraction(soc_out: float, soc_in: float, full_soc: float = 100.0) -> float:
    """Share of a full-swap price billed for a partial pack (energy delivered)."""
    return max(soc_out - soc_in, 0.0) / max(full_soc - soc_in, 1e-6)
