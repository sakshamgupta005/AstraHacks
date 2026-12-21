import pytest

from bg.audit.honesty import check_damaged_log_refusals, check_honesty

RUNS = tuple(range(43, 53))


def measurements(measured=10.0, central=13.0):
    return {
        seed: {"conservative": measured, "central": central, "measured": measured} for seed in RUNS
    }


def test_honesty_uses_inclusive_paired_gate_and_central_mean():
    rows = measurements()
    rows[43]["conservative"] = 11.0
    rows[43]["central"] = 22.0
    rows[44]["central"] = 4.0

    result = check_honesty(RUNS, rows)

    assert result["passes"]
    assert result["conservative_pass_count"] == 9
    assert result["central_mean"] == 13.0
    assert result["measured_mean"] == 10.0
    assert result["runs"][0]["conservative_passes"] is False

    rows[45]["conservative"] = 10.1
    assert not check_honesty(RUNS, rows)["passes"]


@pytest.mark.parametrize(
    ("measured", "central", "passes"),
    (
        (-10.0, -13.0, True),
        (-10.0, -7.0, True),
        (-10.0, -6.99, False),
        (0.0, 0.0, True),
        (0.0, 0.1, False),
    ),
)
def test_central_band_handles_signed_and_zero_measured_means(measured, central, passes):
    result = check_honesty(RUNS, measurements(measured, central))

    assert result["central_passes"] is passes
    assert result["passes"] is passes


def test_missing_run_keeps_its_place_even_if_the_other_nine_pass():
    rows = measurements(10, 10)
    del rows[47]

    result = check_honesty(RUNS, rows)

    assert result["conservative_pass_count"] == 9
    assert result["conservative_passes"]
    assert result["central_passes"] is None
    assert not result["complete"]
    assert not result["passes"]
    assert [row["run_id"] for row in result["runs"]] == list(RUNS)
    assert "missing run" in result["runs"][4]["issues"]


def test_refused_or_nonfinite_estimates_are_explicit():
    rows = measurements(10, 10)
    rows[43]["refused_reason"] = "charger times missing"
    rows[44]["central"] = float("nan")

    result = check_honesty(RUNS, rows)

    assert not result["passes"]
    assert result["central_mean"] is None
    assert result["runs"][0]["issues"] == ["audit refused: charger times missing"]
    assert result["runs"][1]["issues"] == ["central must be a finite number"]


def test_ambiguous_or_unlisted_runs_are_rejected():
    with pytest.raises(ValueError, match="ten expected runs"):
        check_honesty(RUNS[:9], measurements())
    with pytest.raises(ValueError, match="distinct"):
        check_honesty((43,) + RUNS[:9], measurements())
    with pytest.raises(ValueError, match="unexpected case IDs: 53"):
        check_honesty(RUNS, {**measurements(), 53: {}})


def test_damaged_logs_must_clearly_refuse_both_estimates():
    refused = {
        "bucket": "can't tell",
        "reasons": ["charger times missing"],
        "conservative_soh_points": None,
        "central_soh_points": None,
    }
    assert check_damaged_log_refusals(["no-times"], {"no-times": refused})["passes"]

    cases = ("missing", "no-times", "gap", "shift")
    result = check_damaged_log_refusals(
        cases,
        {
            "no-times": refused,
            "gap": {**refused, "bucket": "already lean", "reasons": []},
            "shift": {**refused, "central_soh_points": 0.0},
        },
    )

    assert not result["passes"]
    assert [row["case_id"] for row in result["cases"]] == list(cases)
    assert [row["passes"] for row in result["cases"]] == [False, True, False, False]
    assert result["cases"][0]["issues"] == ["missing audit report"]
    assert result["cases"][3]["issues"] == [
        "central_soh_points must be explicitly null for a damaged log"
    ]
