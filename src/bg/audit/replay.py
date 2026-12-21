"""Read-only charge-delay audit using observed histories and the independent ledger."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from heapq import heappop, heappush
from itertools import pairwise
from math import isfinite
from typing import Any

from bg.audit.schema import AuditLog
from bg.common.config import Params
from bg.ledger.estimator import EstimatorParams, calendar_fade

HIGH_SOC = 90.0
MIN_COVERAGE = timedelta(days=3)
MAX_GAP = timedelta(minutes=30)
HISTORY = timedelta(days=1)
CHARGE_COVER = timedelta(hours=2)
SPARE_PACKS = 2
DEMAND_SHIFT = 0.50
CLEAR_SHARE = 0.10


def _pack_hours(log: AuditLog):
    readings = defaultdict(list)
    outbound = defaultdict(list)
    for sample in sorted(log.samples, key=lambda row: row.at):
        readings[sample.pack_id].append(sample)
    for swap in sorted(log.handouts, key=lambda row: row.at):
        outbound[swap.pack_id].append(swap.at)

    high: dict[str, dict[str, float]] = {}
    observed: dict[str, dict[str, float]] = {}
    gaps = False
    for pack, samples in readings.items():
        high_days: dict[str, float] = defaultdict(float)
        observed_days: dict[str, float] = defaultdict(float)
        handouts = outbound[pack]
        for index, sample in enumerate(samples):
            if not sample.on_site:
                continue
            next_sample = samples[index + 1].at if index + 1 < len(samples) else None
            next_swap = bisect_left(handouts, sample.at)
            stop = min(next_sample or log.ended_at, log.ended_at)
            if next_swap < len(handouts):
                stop = min(stop, handouts[next_swap])
            if stop - sample.at > MAX_GAP:
                gaps = True
                continue
            if next_sample is None and (next_swap == len(handouts) or handouts[next_swap] > stop):
                continue  # do not extrapolate beyond the last observation
            cursor = sample.at.astimezone(UTC)
            while cursor < stop:
                day = cursor.date().isoformat()
                midnight = datetime.combine(cursor.date() + timedelta(days=1), time.min, UTC)
                end = min(stop, midnight)
                hours = (end - cursor).total_seconds() / 3600
                observed_days[day] += hours
                high_days[day] += hours if sample.soc_pct >= HIGH_SOC else 0.0
                cursor = end
        if observed_days:
            high[pack] = dict(high_days)
            observed[pack] = dict(observed_days)
    return high, observed, gaps


def _capacity_ok(windows, chargers: int) -> bool:
    events = [(start, 1) for start, _ in windows] + [(end, -1) for _, end in windows]
    active = 0
    for _, change in sorted(events):  # an ending session frees its plug before a tied start
        active += change
        if active > chargers:
            return False
    return True


def _peak_demand(handouts, now: datetime, cover: timedelta) -> int:
    left = bisect_left(handouts, now - HISTORY)
    right = bisect_left(handouts, now)
    peak = 0
    for i in range(left, right):
        while handouts[i] - handouts[left] >= cover:
            left += 1
        peak = max(peak, i - left + 1)
    return peak


def _plan(log: AuditLog, charges, ready, handouts, delay: timedelta):
    """Choose at each recorded start. A future timestamp contributes only after it is reached."""
    ready_at = [row.at for row in ready]
    reservations: list[datetime] = []
    original_ends: list[tuple[datetime, datetime]] = []
    makeup_ends: list[datetime] = []
    planned = []
    zero = timedelta(0)
    for session in charges:
        now = session.start
        while reservations and reservations[0] <= now:
            heappop(reservations)
        while original_ends and original_ends[0][0] <= now:
            _, end = heappop(original_ends)
            heappush(makeup_ends, end)
        while makeup_ends and makeup_ends[0] <= now:
            heappop(makeup_ends)

        defer = zero
        snapshot = bisect_left(ready_at, now) - 1
        enough_plugs = len(reservations) < log.chargers - 1
        if now - log.started_at >= HISTORY and enough_plugs and snapshot >= 0:
            reading = ready[snapshot]
            drawn = bisect_left(handouts, now) - bisect_left(handouts, reading.at)
            spare = reading.packs - drawn - len(makeup_ends)
            cover = _peak_demand(handouts, now, CHARGE_COVER + delay) + SPARE_PACKS
            if spare >= cover and session.start_soc_pct < HIGH_SOC and now - reading.at <= MAX_GAP:
                defer = delay

        planned.append(defer)
        heappush(reservations, session.end + defer)
        if defer:
            heappush(original_ends, (session.end, session.end + defer))
    return planned


def _deadlines(log: AuditLog, charges) -> list[datetime]:
    pack_events = defaultdict(list)
    for handout in log.handouts:
        pack_events[handout.pack_id].append(handout.at)
    for session in charges:
        pack_events[session.pack_id].append(session.start)
    for events in pack_events.values():
        events.sort()

    deadlines = []
    for session in charges:
        events = pack_events[session.pack_id]
        next_event = bisect_right(events, session.start)
        deadlines.append(events[next_event] if next_event < len(events) else log.ended_at)
    return deadlines


def _score(ep, charges, deadlines, plan, chargers: int):
    windows = [(ch.start + delay, ch.end + delay) for ch, delay in zip(charges, plan, strict=True)]
    if any(end > deadline for (_, end), deadline in zip(windows, deadlines, strict=True)):
        return None, 0.0, "The delayed plan would miss a handout, another charge, or the log end."
    if not _capacity_ok(windows, chargers):
        return None, 0.0, "The delayed plan would need more chargers than the site has."

    saving = 0.0
    high_hours = 0.0
    for session, delay in zip(charges, plan, strict=True):
        if not delay:
            continue
        days = delay.total_seconds() / 86400
        low = calendar_fade(ep, session.temp_c, session.start_soc_pct, days, session.age_days)
        full = calendar_fade(ep, session.temp_c, session.end_soc_pct, days, session.age_days)
        saving += float(full - low)
        if session.end_soc_pct >= HIGH_SOC:
            high_hours += days * 24
    if not isfinite(saving):
        return (
            None,
            0.0,
            "Logged temperatures and ages are outside the estimator's numerical range.",
        )
    return max(saving, 0.0), high_hours, None


def audit(log: AuditLog, params: Params) -> dict[str, Any]:
    """Estimate one station's calendar-wear opportunity in SoH points, never a field claim."""
    high, observed, pack_gaps = _pack_hours(log)
    ready = sorted(log.ready, key=lambda row: row.at)
    handouts = sorted(row.at for row in log.handouts)
    charges = sorted(log.charges, key=lambda row: (row.start, row.pack_id))
    deadlines = _deadlines(log, charges)
    reasons = []
    if log.ended_at - log.started_at < MIN_COVERAGE:
        reasons.append("The log covers fewer than three days.")
    if not charges:
        reasons.append("Completed charger sessions with start and end times are missing.")
    if not observed:
        reasons.append("There are no observed on-site pack telemetry intervals.")
    ready_times = [log.started_at, *(row.at for row in ready), log.ended_at]
    if not ready or pack_gaps or any(b - a > MAX_GAP for a, b in pairwise(ready_times)):
        reasons.append("The telemetry or ready-stock log has a clock gap over 30 minutes.")
    if not handouts:
        reasons.append("There are no recorded pack handouts to estimate demand from.")
    else:
        midpoint = log.started_at + (log.ended_at - log.started_at) / 2
        first = bisect_left(handouts, midpoint)
        second = len(handouts) - first
        if abs(second - first) > first * DEMAND_SHIFT:
            reasons.append(
                "Handout demand changed by more than half between the two halves of the log."
            )
    if charges and (
        not _capacity_ok([(row.start, row.end) for row in charges], log.chargers)
        or any(row.end > deadline for row, deadline in zip(charges, deadlines, strict=True))
        or len({(row.pack_id, row.start) for row in charges}) != len(charges)
        or {(row.pack_id, row.start) for row in charges}
        & {(row.pack_id, row.at) for row in log.handouts}
    ):
        reasons.append(
            "Recorded charges conflict with charger capacity or another event for the same pack."
        )

    report: dict[str, Any] = {
        "station_id": log.station_id,
        "high_soc_hours_by_pack_day": high,
        "observed_hours_by_pack_day": observed,
        "conservative_soh_points": None,
        "central_soh_points": None,
        "bucket": "can't tell",
        "reasons": reasons,
    }
    if reasons:
        return report

    ep = EstimatorParams.from_params(params)
    conservative, moved_hours, conservative_reason = _score(
        ep,
        charges,
        deadlines,
        _plan(log, charges, ready, handouts, timedelta(minutes=15)),
        log.chargers,
    )
    central, central_hours, central_reason = _score(
        ep,
        charges,
        deadlines,
        _plan(log, charges, ready, handouts, timedelta(minutes=30)),
        log.chargers,
    )
    if conservative_reason or central_reason:
        if conservative_reason:
            reasons.append(f"Conservative estimate: {conservative_reason}")
        if central_reason:
            reasons.append(f"Central estimate: {central_reason}")
        return report

    assert conservative is not None and central is not None
    conservative = min(conservative, central)
    report["conservative_soh_points"] = conservative
    report["central_soh_points"] = central
    total_high = sum(sum(days.values()) for days in high.values())
    total_observed = sum(sum(days.values()) for days in observed.values())
    if (
        conservative > 0
        and total_high > 0
        and min(moved_hours, central_hours) >= total_high * CLEAR_SHARE
    ):
        report["bucket"] = "clear saving"
    elif central > 0:
        report["bucket"] = "small saving"
    elif total_high <= total_observed * CLEAR_SHARE:
        report["bucket"] = "already lean"
    else:
        report["conservative_soh_points"] = None
        report["central_soh_points"] = None
        reasons.append("Neither tested delay had enough spare stock and plugs.")
    return report
