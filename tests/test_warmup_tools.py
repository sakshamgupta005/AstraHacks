"""Regression tests for scripts/warmup_k.py and scripts/warmup_library.py (PART_2C_review)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import warmup_k
import warmup_library


def _write_run(d: Path, failed_daily: list[float]) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    daily = []
    wear = failed = 0.0
    for i, f in enumerate([0.0, *failed_daily]):
        wear += 100.0
        failed += f
        daily.append({"el_d": i + 1, "wear": wear, "stranded": failed, "partial": 0, "stock": [10]})
    (d / "meta.json").write_text(json.dumps({"daily": daily}), encoding="utf-8")
    return d


def _meta(packs=14000, seed=43, days=7.0, drivers=1852, stations=44, **extra) -> dict:
    base = {
        "world": "v2",
        "world_version": "v4",
        "policy": "scheduler",
        "crn": True,
        "batteries": packs,
        "seed": seed,
        "days": days,
        "drivers": drivers,
        "stations": stations,
    }
    return {**base, **extra}


def test_warmup_k_reports_unsettled_instead_of_raising(tmp_path, monkeypatch, capsys):
    run = _write_run(tmp_path / "u", [10, 10, 10, 10, 10, 40])
    k, _ = warmup_k.pick_k([run])
    assert k is None
    monkeypatch.setattr(sys, "argv", ["warmup_k.py", str(run)])
    warmup_k.main()
    assert "K = UNSETTLED (1 seeds)" in capsys.readouterr().out


def test_warmup_k_returns_settled_day(tmp_path):
    run = _write_run(tmp_path / "s", [10, 10, 10, 10, 10, 10, 10])
    k, _ = warmup_k.pick_k([run])
    assert k == warmup_k.K_MIN


def test_warmup_library_is_ready_requires_matching_pair(tmp_path, monkeypatch):
    monkeypatch.setattr(warmup_library, "ROOT", tmp_path)
    pkl = warmup_library.path_for(14000, 43, 7)
    meta_p = warmup_library.meta_path_for(14000, 43, 7)
    assert not warmup_library.is_ready(14000, 43, 7, 1852, 44)

    pkl.write_bytes(b"pkl")
    assert not warmup_library.is_ready(14000, 43, 7, 1852, 44)  # missing sidecar

    meta_p.write_text("{not json", encoding="utf-8")
    assert not warmup_library.is_ready(14000, 43, 7, 1852, 44)  # corrupt sidecar

    meta_p.write_text(json.dumps(_meta(drivers=999)), encoding="utf-8")
    assert not warmup_library.is_ready(14000, 43, 7, 1852, 44)  # mismatched drivers

    meta_p.write_text(json.dumps(_meta(stations=12)), encoding="utf-8")
    assert not warmup_library.is_ready(14000, 43, 7, 1852, 44)  # mismatched stations

    meta_p.write_text(json.dumps(_meta(world_version="v3")), encoding="utf-8")
    assert not warmup_library.is_ready(14000, 43, 7, 1852, 44)  # mismatched world_version

    meta_p.write_text(json.dumps(_meta(crn=False)), encoding="utf-8")
    assert not warmup_library.is_ready(14000, 43, 7, 1852, 44)  # mismatched crn

    meta_p.write_text(json.dumps(_meta()), encoding="utf-8")
    assert warmup_library.is_ready(14000, 43, 7, 1852, 44)


def test_warmup_library_exits_nonzero_when_worker_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(warmup_library, "ROOT", tmp_path)
    # seed 43 is already valid -> skipped; seed 44 fails -> parent must exit non-zero
    warmup_library.path_for(14000, 43, 7).write_bytes(b"pkl")
    warmup_library.meta_path_for(14000, 43, 7).write_text(json.dumps(_meta(seed=43)), "utf-8")
    seen = []

    def fake_run(cmd, capture_output, text):
        seen.append(cmd)
        return SimpleNamespace(returncode=1, stderr="boom")

    monkeypatch.setattr(warmup_library.subprocess, "run", fake_run)
    monkeypatch.setattr(
        sys,
        "argv",
        ["warmup_library.py", "--days", "7", "--batteries", "14000", "--seeds", "43", "44"],
    )
    with pytest.raises(SystemExit) as exc:
        warmup_library.main()
    assert exc.value.code == 1
    assert len(seen) == 1
    assert "44" in seen[0]
