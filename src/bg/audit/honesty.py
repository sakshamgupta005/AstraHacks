"""Offline checks for the audit's paired estimates and damaged-log refusals."""

from collections.abc import Mapping, Sequence
from math import isfinite
from numbers import Real
from statistics import fmean
from typing import Any

CaseID = str | int


def _check_cases(expected: Sequence[CaseID], rows: Mapping[CaseID, object]) -> None:
    if any(type(item) not in (int, str) or not str(item).strip() for item in expected):
        raise ValueError("case IDs must be integers or nonempty strings")
    if not expected or len(set(expected)) != len(expected):
        raise ValueError("expected case IDs must be nonempty and distinct")
    if extras := rows.keys() - set(expected):
        raise ValueError(f"unexpected case IDs: {', '.join(sorted(map(repr, extras)))}")


def _value(row: Mapping[str, object], key: str, issues: list[str]) -> float | None:
    value = row.get(key)
    if value is None:
        issues.append(f"missing {key}")
        return None
    if isinstance(value, Real) and not isinstance(value, bool):
        try:
            number = float(value)
        except OverflowError:
            number = float("inf")
        if isfinite(number):
            return number
    issues.append(f"{key} must be a finite number")
    return None


def check_honesty(
    expected_run_ids: Sequence[CaseID],
    runs: Mapping[CaseID, Mapping[str, object] | None],
) -> dict[str, Any]:
    """Score ten paired run IDs supplied before evaluating the audit.

    Each input mapping holds `conservative`, `central`, and `measured` wear savings
    in the same units. An estimate can be null or absent. An optional nonempty
    `refused_reason` marks a refused estimate, even if the row also has numbers.
    Omitted rows and null rows stay visible in the result. Unlisted IDs are errors.

    The conservative gate is inclusive on at least nine of ten complete pairs.
    The central mean must fall within 30% of the absolute measured mean, centered
    on that measured mean. A zero measured mean gives a zero-width band. Refused
    or missing values prevent an overall pass. The `runs` list follows input order.
    """
    if len(expected_run_ids) != 10:
        raise ValueError("the honesty check requires exactly ten expected runs")
    _check_cases(expected_run_ids, runs)

    details = []
    measured_values = []
    central_values = []
    conservative_pass_count = 0
    for run_id in expected_run_ids:
        issues = []
        given = runs.get(run_id)
        row = given if given is not None else {}
        if given is None:
            issues.append("missing run")
        reason = row.get("refused_reason")
        refused = isinstance(reason, str) and bool(reason.strip())
        if refused:
            issues.append(f"audit refused: {reason}")
        elif reason is not None:
            issues.append("refused_reason must be a nonempty string")

        conservative = _value(row, "conservative", issues)
        central = _value(row, "central", issues)
        measured = _value(row, "measured", issues)
        conservative_result = None
        if conservative is not None and measured is not None and reason is None:
            conservative_result = conservative <= measured
            conservative_pass_count += int(conservative_result)
        if measured is not None:
            measured_values.append(measured)
        if central is not None and reason is None:
            central_values.append(central)
        details.append(
            {
                "run_id": run_id,
                "conservative": conservative,
                "central": central,
                "measured": measured,
                "conservative_passes": conservative_result,
                "issues": issues,
            }
        )

    complete = all(not row["issues"] for row in details)
    measured_mean = fmean(measured_values) if len(measured_values) == 10 else None
    central_mean = fmean(central_values) if len(central_values) == 10 else None
    central_passes = None
    if central_mean is not None and measured_mean is not None:
        band = 0.30 * abs(measured_mean)
        central_passes = measured_mean - band <= central_mean <= measured_mean + band
    conservative_passes = conservative_pass_count >= 9
    return {
        "passes": complete and conservative_passes and central_passes is True,
        "complete": complete,
        "conservative_pass_count": conservative_pass_count,
        "conservative_passes": conservative_passes,
        "central_passes": central_passes,
        "central_mean": central_mean,
        "measured_mean": measured_mean,
        "runs": details,
    }


def check_damaged_log_refusals(
    expected_case_ids: Sequence[CaseID],
    reports: Mapping[CaseID, Mapping[str, object]],
) -> dict[str, Any]:
    """Check preselected damaged logs without evaluating any real logs here.

    Each report must have a `can't tell` bucket, at least one nonempty `reasons`
    entry, and null values for both `conservative_soh_points` and
    `central_soh_points`. Missing reports fail their case and appear in `cases`.
    """
    _check_cases(expected_case_ids, reports)

    cases = []
    for case_id in expected_case_ids:
        report = reports.get(case_id)
        issues = []
        bucket = None
        reasons = []
        if report is None:
            issues.append("missing audit report")
        else:
            bucket = report.get("bucket")
            if bucket != "can't tell":
                issues.append("damaged log did not receive a can't tell verdict")
            given_reasons = report.get("reasons")
            if (
                isinstance(given_reasons, (list, tuple))
                and given_reasons
                and all(isinstance(reason, str) and reason.strip() for reason in given_reasons)
            ):
                reasons = list(given_reasons)
            else:
                issues.append("missing plain-language refusal reasons")
            for name in ("conservative_soh_points", "central_soh_points"):
                if name not in report or report[name] is not None:
                    issues.append(f"{name} must be explicitly null for a damaged log")
        cases.append(
            {
                "case_id": case_id,
                "bucket": bucket,
                "reasons": reasons,
                "passes": not issues,
                "issues": issues,
            }
        )
    return {"passes": all(case["passes"] for case in cases), "cases": cases}
