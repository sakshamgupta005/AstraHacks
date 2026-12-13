"""Honesty guard: every parameter has value + unit + source, and nothing is 'measured' yet."""

from __future__ import annotations

ALLOWED_PREFIXES = (
    "lab paper",
    "approx ",
    "assumption",
    "physical constant",
    "field-measured",
    "UNVERIFIED",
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


def test_paper_citations_are_not_dressed_as_verified(params):
    """A value citing a paper we haven't checked must say UNVERIFIED, never 'lab paper:'."""
    for path, leaf in params.leaves():
        src = str(leaf["source"])
        if "Naumann" in src:
            assert src.startswith("UNVERIFIED"), f"{path} cites a paper we haven't verified"
