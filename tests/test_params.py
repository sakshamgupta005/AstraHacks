"""Honesty guard: every parameter has value + unit + source, and nothing is 'measured' yet."""

from __future__ import annotations

ALLOWED_PREFIXES = (
    "lab paper",
    "approx ",
    "assumption",
    "physical constant",
    "field-measured",
    "UNVERIFIED",
    "Schimpe et al. 2018",
    "driver reviews",
    "fitted on simulated data",
)


def test_every_param_has_value_unit_source(params):
    for path, leaf in params.leaves():
        assert "bad" not in leaf, f"{path} is not a {{value, unit, source}} leaf"
        assert set(leaf) >= {"value", "unit", "source"}, path
        assert str(leaf["source"]).strip(), f"{path} has an empty source"


def test_sources_are_classified(params):
    for path, leaf in params.leaves():
        assert str(leaf["source"]).startswith(ALLOWED_PREFIXES), (
            f"{path}: source must start with one of {ALLOWED_PREFIXES}"
        )


def test_nothing_is_labelled_measured_without_field_data(params):
    """We have no Battery Smart field data yet. Flip this test only when we do."""
    for path, leaf in params.leaves():
        src = str(leaf["source"]).lower()
        assert not src.startswith("field-measured"), f"{path} claims field data we don't have"
        if "measured" in src:
            assert "to be field-measured" in src, f"{path}: 'measured' only as a to-do"


def test_weather_has_twelve_months(params):
    assert len(params("weather.monthly_max_c")) == 12
    assert len(params("weather.monthly_min_c")) == 12
    assert all(
        hi > lo
        for hi, lo in zip(
            params("weather.monthly_max_c"), params("weather.monthly_min_c"), strict=True
        )
    )


def test_ageing_truth_is_sourced_from_the_verified_paper(params):
    """Day 3: the truth model is Schimpe et al. 2018 (checked against the PDF); the
    unverified from-memory Naumann citations are gone."""
    for path, leaf in params.leaves():
        src = str(leaf["source"])
        assert "Naumann" not in src and not src.startswith("UNVERIFIED"), path
        if path.startswith("aging."):
            assert src.startswith("Schimpe et al. 2018 JES 165 A181"), path
