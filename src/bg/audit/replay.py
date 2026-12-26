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


def _merge_intervals(spans: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(spans):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _dedupe_samples(samples):
    seen: dict[tuple[str, datetime], Any] = {}
    conflict = False
    for sample in samples:
        key = (sample.pack_id, sample.at.astimezone(UTC))
        prev = seen.get(key)
        if prev is None:
            seen[key] = sample
        elif prev.soc_pct != sample.soc_pct or prev.on_site != sample.on_site:
            conflict = True
    return list(seen.values()), conflict


def _dedupe_ready(ready):
    seen: dict[datetime, Any] = {}
    conflict = False
    for row in ready:
        key = row.at.astimezone(UTC)
        prev = seen.get(key)
        if prev is None:
            seen[key] = row
        elif prev.packs != row.packs:
            conflict = True
    return sorted(seen.values(), key=lambda row: row.at.astimezone(UTC)), conflict


def _pack_hours(log: AuditLog):
    deduped, sample_conflict = _dedupe_samples(log.samples)
    readings = defaultdict(list)
    outbound = defaultdict(list)
    for sample in sorted(deduped, key=lambda row: row.at.astimezone(UTC)):
        readings[sample.pack_id].append(sample)
    for swap in sorted(log.handouts, key=lambda row: row.at.astimezone(UTC)):
        outbound[swap.pack_id].append(swap.at.astimezone(UTC))

    high: dict[str, dict[str, float]] = {}
    observed: dict[str, dict[str, float]] = {}
    segments: dict[str, list[tuple[datetime, datetime, bool]]] = defaultdict(list)
    gaps = False
    ended_at = log.ended_at.astimezone(UTC)
    for pack, samples in readings.items():
        high_days: dict[str, float] = defaultdict(float)
        observed_days: dict[str, float] = defaultdict(float)
        handouts = outbound[pack]
        for index, sample in enumerate(samples):
            if not sample.on_site:
                continue
            start_utc = sample.at.astimezone(UTC)
            next_sample = (
                samples[index + 1].at.astimezone(UTC) if index + 1 < len(samples) else None
            )
            next_swap = bisect_left(handouts, start_utc)
            stop = min(next_sample or ended_at, ended_at)
            if next_swap < len(handouts):
                stop = min(stop, handouts[next_swap])
            if stop - start_utc > MAX_GAP:
                gaps = True
                continue
            if next_sample is None and (next_swap == len(handouts) or handouts[next_swap] > stop):
                continue  # do not extrapolate beyond the last observation
            is_high = sample.soc_pct >= HIGH_SOC
            if stop > start_utc:
                segments[pack].append((start_utc, stop, is_high))
            cursor = start_utc
            while cursor < stop:
                day = cursor.date().isoformat()
                midnight = datetime.combine(cursor.date() + timedelta(days=1), time.min, UTC)
                end = min(stop, midnight)
                hours = (end - cursor).total_seconds() / 3600
                observed_days[day] += hours
                high_days[day] += hours if is_high else 0.0
                cursor = end
        if observed_days:
            high[pack] = dict(high_days)
            observed[pack] = dict(observed_days)
    return high, observed, gaps, sample_conflict, segments


def _scored_window_hours(charges, deadlines, segments):
    """Require on-site coverage over each scored pack's high-charge interval."""
    windows_by_pack: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    for session, deadline in zip(charges, deadlines, strict=True):
        if session.end_soc_pct >= HIGH_SOC:
            windows_by_pack[session.pack_id].append(
                (session.end.astimezone(UTC), deadline.astimezone(UTC))
            )

    missing = False
    scored_high = 0.0
    scored_observed = 0.0
    for pack, raw_windows in windows_by_pack.items():
        windows = _merge_intervals(raw_windows)
        segs = segments.get(pack, [])
        merged_obs = _merge_intervals([(a, b) for a, b, _ in segs])
        for w_start, w_end in windows:
            if not any(a <= w_start and w_end <= b for a, b in merged_obs):
                missing = True
                continue
            for s_start, s_end, is_high in segs:
                ov_start = max(w_start, s_start)
                ov_end = min(w_end, s_end)
                if ov_end > ov_start:
                    hrs = (ov_end - ov_start).total_seconds() / 3600
                    scored_observed += hrs
                    if is_high:
                        scored_high += hrs
    return scored_high, scored_observed, missing


def _credited_high_charge_supported(charges, plans, segments) -> bool:
    """Reject low on-site readings at any high-charge end and require high charge across delays."""
    for session in charges:
        if session.end_soc_pct < HIGH_SOC:
            continue
        end_utc = session.end.astimezone(UTC)
        if any(
            not is_high and a <= end_utc < b for a, b, is_high in segments.get(session.pack_id, [])
        ):
            return False
    high_by_pack: dict[str, list[tuple[datetime, datetime]]] = {}
    for plan in plans:
        for session, delay in zip(charges, plan, strict=True):
            if not delay or session.end_soc_pct < HIGH_SOC:
                continue
            pack = session.pack_id
            if pack not in high_by_pack:
                high_by_pack[pack] = _merge_intervals(
                    [(a, b) for a, b, is_high in segments.get(pack, []) if is_high]
                )
            start = session.end.astimezone(UTC)
            end = start + delay
            if not any(a <= start and end <= b for a, b in high_by_pack[pack]):
                return False
    return True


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
    high, observed, pack_gaps, sample_conflict, segments = _pack_hours(log)
    ready, ready_conflict = _dedupe_ready(log.ready)
    handouts = sorted(row.at.astimezone(UTC) for row in log.handouts)
    charges = sorted(log.charges, key=lambda row: (row.start.astimezone(UTC), row.pack_id))
    deadlines = _deadlines(log, charges)
    scored_high, scored_observed, missing_scored_cov = _scored_window_hours(
        charges, deadlines, segments
    )
    reasons = []
    if sample_conflict:
        reasons.append("Conflicting pack telemetry readings exist at the same UTC timestamp.")
    if ready_conflict:
        reasons.append("Conflicting ready-stock readings exist at the same UTC timestamp.")
    if log.ended_at - log.started_at < MIN_COVERAGE:
        reasons.append("The log covers fewer than three days.")
    if not charges:
        reasons.append("Completed charger sessions with start and end times are missing.")
    if not observed:
        reasons.append("There are no observed on-site pack telemetry intervals.")
    elif charges and missing_scored_cov:
        reasons.append(
            "Observed on-site telemetry does not cover the high-charge interval "
            "for every scored pack."
        )
    ready_times = [
        log.started_at.astimezone(UTC),
        *(row.at.astimezone(UTC) for row in ready),
        log.ended_at.astimezone(UTC),
    ]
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
    conservative_plan = _plan(log, charges, ready, handouts, timedelta(minutes=15))
    central_plan = _plan(log, charges, ready, handouts, timedelta(minutes=30))
    conservative, moved_hours, conservative_reason = _score(
        ep, charges, deadlines, conservative_plan, log.chargers
    )
    central, central_hours, central_reason = _score(
        ep, charges, deadlines, central_plan, log.chargers
    )
    if conservative_reason or central_reason:
        if conservative_reason:
            reasons.append(f"Conservative estimate: {conservative_reason}")
        if central_reason:
            reasons.append(f"Central estimate: {central_reason}")
        return report
    if not _credited_high_charge_supported(charges, (conservative_plan, central_plan), segments):
        reasons.append("Pack telemetry contradicts high charge during the credited delay interval.")
        return report
    if not _credited_high_charge_supported(charges, (conservative_plan, central_plan), segments):
        reasons.append(
            "Pack telemetry contradicts high charge at session end or during the "
            "credited delay interval."
        )
        return report

    assert conservative is not None and central is not None
    conservative = min(conservative, central)
    report["conservative_soh_points"] = conservative
    report["central_soh_points"] = central
    if (
        conservative > 0
        and scored_high > 0
        and min(moved_hours, central_hours) >= scored_high * CLEAR_SHARE
    ):
        report["bucket"] = "clear saving"
    elif central > 0:
        report["bucket"] = "small saving"
    elif scored_high <= scored_observed * CLEAR_SHARE:
        report["bucket"] = "already lean"
    else:
        report["conservative_soh_points"] = None
        report["central_soh_points"] = None
        reasons.append("Neither tested delay had enough spare stock and plugs.")
    return report
