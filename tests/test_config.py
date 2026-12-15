"""Typed config: floats stay floats, counts refuse fractions (the 0.3 -> 0 noise bug)."""

import copy

import pytest

from bg.common.config import (
    INT_UNITS,
    Params,
    coerce_override,
    load_params,
    load_sim_config,
    validate_sim_config,
)


def fresh() -> Params:
    return Params(copy.deepcopy(load_params().tree))


def test_noise_override_keeps_fraction():
    p = fresh()
    assert isinstance(p("scheduler.forecast_noise_frac"), float)  # YAML literal is 0
    assert p.override("scheduler.forecast_noise_frac", "0.3") == pytest.approx(0.3)
    assert p("scheduler.forecast_noise_frac") == pytest.approx(0.3)


def test_count_param_refuses_fraction():
    p = fresh()
    with pytest.raises(ValueError):
        p.override("scheduler.spare_packs", "1.5")
    assert p.override("scheduler.spare_packs", "3") == 3


def test_switch_param():
    p = fresh()
    assert p.override("staging.enabled", "1") == 1
    with pytest.raises(ValueError):
        coerce_override({"value": True}, "0.5")


def test_every_leaf_typed():
    for path, leaf in load_params().leaves():
        assert "bad" not in leaf, path
        v = leaf["value"]
        if isinstance(v, int) and not isinstance(v, bool):
            assert leaf.get("unit") in INT_UNITS, f"{path}: int value with unit {leaf.get('unit')}"


def test_sim_config_typed():
    cfg = load_sim_config()
    assert isinstance(cfg["world"]["drivers_per_battery"], float)
    bad = copy.deepcopy(cfg)
    bad["world"]["drivers_per_battery"] = "lots"
    with pytest.raises(ValueError):
        validate_sim_config(bad)
    assert coerce_override({"value": 0.37}, "0.3") == pytest.approx(0.3)


def test_live_totals_inputs_exist():
    """Every live frame reads these savings inputs (a renamed key broke all WS frames)."""
    from bg.api.v1.company import savings_inputs

    inp = savings_inputs()
    for k in ("ledger_fade_pct_baseline", "ledger_fade_pct_scheduler", "model_packs", "model_days"):
        assert k in inp
