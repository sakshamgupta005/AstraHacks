from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from bg.common.config import load_params
from bg.learn.closed import FEATURES, Controller, reserve, slot
from bg.learn.imitation import examples


def station():
    now = datetime(2027, 2, 1, tzinfo=UTC)
    inv = SimpleNamespace(ready=[[0]], charging=[[]], waiting=[[1, 2, 3]], free_chargers=[[0, 1]])
    return SimpleNamespace(
        inventory=inv,
        soc=np.array([100.0, 45.0, 20.0, 60.0]),
        start_ts=now - timedelta(hours=1),
        now=now,
        returned_at=np.zeros(4),
        plug_rest_s=[1],
        stations=SimpleNamespace(n_chargers=[2]),
        local_hour=lambda _: 6.0,
        open_mask=lambda _: np.array([True]),
        close_h=[22],
    )


def test_shield_and_lock_respect_plugs_and_rest(tmp_path):
    w = station()
    ctl = Controller(load_params(), "rule", tmp_path)
    ctl.cover = [2]
    cmds = []
    ctl.shield(w, w.now, cmds)
    assert [c.battery for c in cmds] == [1]
    ctl.force = {0}
    ctl.shield(w, w.now, cmds)
    assert [c.battery for c in cmds] == [1, 2]
    w.returned_at[2] = 3600
    cmds = []
    ctl.shield(w, w.now, cmds)
    assert [c.battery for c in cmds] == [1]


def test_upper_quantile_includes_rush_and_bookings(tmp_path):
    w = station()
    ctl = Controller(load_params(), "rule", tmp_path)
    prof = np.array([0.0, 0.0, 12.0, 0.0, 0.0])
    firm = np.array([0.0, 0.0, 2.0, 0.0, 0.0])
    features, rush, pre = slot(w, w.now, 0, prof, 1.0, firm, ctl.upper, True, False)
    assert not rush and pre
    assert len(features) == len(FEATURES)
    assert features[FEATURES.index("peak")] == 14
    assert reserve(prof, firm, 1.0, ctl.upper, 2) > 14
    assert "future" not in FEATURES


def test_teacher_uses_only_remaining_handouts_and_releases_end_stock(tmp_path):
    w = station()
    ctl = Controller(load_params(), "rule", tmp_path)
    w.inventory.ready = [list(range(6))]
    ctl.future = [np.array([w.now.timestamp(), w.now.timestamp() + 60])]
    assert len(ctl.hindsight(w, w.now)) == 1
    assert not ctl.hindsight(w, w.now + timedelta(seconds=60))


@pytest.mark.parametrize("seed", [50000, 60000, 69999, 400000])
def test_imitation_rejects_unavailable_splits_before_loading(tmp_path, seed):
    with pytest.raises(ValueError):
        examples(tmp_path, [seed], "teacher")


def test_paired_gate_requires_all_worlds_and_both_service_metrics():
    pytest.importorskip("scipy")
    from scripts.learn.score_closed import VALIDATION, summarize

    rows = [
        dict(
            seed=i,
            arm=a,
            cut=cut,
            raw=cut,
            failed=5,
            partial=3,
            rate=1.0,
            rush=0,
            below_baseline=0,
            below_cover=0,
        )
        for i in VALIDATION
        for a, cut in [("baseline", 0), ("rule", 4), ("trees", 6)]
    ]
    assert summarize(rows)["trees"]["pass"]
    for field in ("failed", "partial", "rate"):
        rows[-1][field] += 1
        assert not summarize(rows)["trees"]["pass"]
        rows[-1][field] -= 1
    with pytest.raises(ValueError):
        summarize(rows[:-1])
