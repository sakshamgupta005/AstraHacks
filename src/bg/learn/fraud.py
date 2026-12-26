"""B6 fraud radar (Guardian side). Reads only swap records as the shops log them, the
vehicle's own telemetry around each record (charge just before and just after), station
positions and Guardian's own offer log. Flags station-days:

- two places at once: the same vehicle logged at two shops closer in time than the road
  allows (> `speed_kmh`); the shop whose record is the odd one out is flagged;
- ghost swap: a logged swap with no step up in the vehicle's own charge;
- under-charged handover: the vehicle's new pack is well below full while full packs stayed
  on that shelf (station telemetry), and no partial or evening offer was logged for it.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np


def radar(
    rec: np.ndarray,
    lat: np.ndarray,
    lon: np.ndarray,
    full: float,
    speed_kmh: float = 40.0,
    ghost_step: float = 10.0,
    under_gap: float = 12.0,
    under_min: int = 3,
) -> dict[tuple[int, int], set[str]]:
    """rec columns: t_s, day, driver, station, veh_before, veh_after, offer_logged,
    full packs left on the shelf.
    Returns {(station, day): {kinds}}."""
    flags: dict[tuple[int, int], set[str]] = defaultdict(set)
    if rec.size == 0:
        return flags
    t, day, drv, st = rec[:, 0], rec[:, 1].astype(int), rec[:, 2].astype(int), rec[:, 3].astype(int)
    vb, va, off = rec[:, 4], rec[:, 5], rec[:, 6].astype(bool)
    # two places at once
    order = np.lexsort((t, drv))
    odd: dict[tuple[int, int], int] = defaultdict(int)
    for a, b in zip(order[:-1], order[1:], strict=True):
        if drv[a] != drv[b] or st[a] == st[b]:
            continue
        km = np.hypot(lat[st[a]] - lat[st[b]], (lon[st[a]] - lon[st[b]]) * 0.877) * 111.0
        dt_h = max((t[b] - t[a]) / 3600.0, 1e-6)
        if km / dt_h > speed_kmh and km > 1.0:
            # the record without a real step in the vehicle's charge is the odd one out
            bad = b if (va[b] - vb[b]) < (va[a] - vb[a]) else a
            odd[(int(st[bad]), int(day[bad]))] += 1
    for k in odd:
        flags[k].add("two_places")
    # ghost swaps: no step in the vehicle's own charge
    ghost = (va - vb) < ghost_step
    for i in np.nonzero(ghost)[0]:
        flags[(int(st[i]), int(day[i]))].add("ghost")
    # under-charged handovers without a logged offer
    under = ~ghost & (va < full - under_gap) & ~off & (rec[:, 7] >= 1)
    cnt: dict[tuple[int, int], int] = defaultdict(int)
    for i in np.nonzero(under)[0]:
        cnt[(int(st[i]), int(day[i]))] += 1
    for k, c in cnt.items():
        if c >= under_min:
            flags[k].add("under_charged")
    return flags


def score(
    flags: dict,
    truth: list[dict],
    *,
    observed_days: set[tuple[int, int]] | None = None,
    review_rupees: float | None = None,
) -> dict:
    """Score after detection against independent station-day evaluation labels.

    For Part 12 pass the complete labeled station-day panel. Treat each day without
    a positive label in the panel as clean. A shop with any planted incident is excluded
    from the always-honest shop denominator. Review cost is an input assumption
    per false station-day alert, including clean days at sometimes-flagged shops.
    """
    tset = {(int(x["station"]), int(x["day"])) for x in truth}
    fset = set(flags)
    tp = fset & tset
    result = {
        "flagged": len(fset),
        "planted": len(tset),
        "true_pos": len(tp),
        "precision": len(tp) / max(len(fset), 1),
        "recall": len(tp) / max(len(tset), 1),
        "caught": [
            {**x, "caught_kinds": sorted(flags.get((int(x["station"]), int(x["day"])), []))}
            for x in truth
        ],
    }
    if observed_days is None:
        if review_rupees is not None:
            raise ValueError("review cost requires an observed station-day panel")
        return result
    if not observed_days or not (tset | fset) <= observed_days:
        raise ValueError("the observed panel must cover every incident and alert")
    if review_rupees is not None and (not np.isfinite(review_rupees) or review_rupees < 0):
        raise ValueError("review cost must be finite and nonnegative")
    honest = {s for s, _ in observed_days} - {s for s, _ in tset}
    false_days = fset - tset
    accused = {s for s, _ in false_days} & honest
    result.update(
        precision=len(tp) / len(fset) if fset else None,
        recall=len(tp) / len(tset) if tset else None,
        observed_station_days=len(observed_days),
        false_alert_days=len(false_days),
        missed_days=len(tset - fset),
        honest_shops=len(honest),
        honest_shops_flagged=len(accused),
        flagged_per_100_honest_shops=100 * len(accused) / len(honest) if honest else None,
        false_alert_review_rupees=len(false_days) * review_rupees
        if review_rupees is not None
        else None,
    )
    return result
