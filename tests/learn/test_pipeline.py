"""Unit checks with observable fixtures, no live worlds or held-out seeds."""

import json
from dataclasses import asdict

import numpy as np
import pytest

from bg.learn.dataset import FEATURES, NODE, conflicts, decisions
from bg.learn.expert import CONTINUE, HOLD, START, Replay
from bg.learn.validation import admissible, select
from bg.learn.value_model import GraphValues, choose, explain, graph_net, read
from bg.learn.worlds import Settings


@pytest.fixture
def paired():
    jobs = [
        dict(
            pack=i,
            station=0,
            arrival=0,
            end=420,
            age=360.0,
            temp=25.0,
            soc=20.0,
            target=100.0,
            starts=[0],
            visit=0,
        )
        for i in range(2)
    ]
    snapshot = dict(
        hour=10.0, weather=26.0, p50=3, p90=5, drivers=[[i, 70.0, i + 0.1, 1] for i in range(4)]
    )
    return Replay(
        dict(
            jobs=jobs,
            chargers=[2],
            ids=[1],
            coords=[[28.65, 77.22]],
            context=[[snapshot]] * 60,
            opens=[[True]] * 600,
            stranded=0,
            failed=0,
            oracle=dict(wait_h_limited=0.0),
        )
    )


def test_replay_preserves_units_and_restores_missing_charge(paired):
    r = paired
    start = np.full(2, 400)
    m = r.metrics(start)
    assert (m["failed"], m["partial"], m["visits"], m["unfilled"]) == (1, 2, 1, 2)
    assert m["wear"] > r.wear(r.ids, start, r.arrival, r.end).sum()
    with pytest.raises(ValueError, match="deadline"):
        r.check(start)
    assert 210 < r.duration[0] < 300  # real taper beyond 98% at 105.5 min


def test_teacher_rollouts_and_masks(paired):
    pytest.importorskip("ortools")
    pytest.importorskip("pandas")
    r = paired
    starts, _ = r.solve()
    m = r.benchmark(starts)
    assert m["teacher"]["failed"] == m["teacher"]["partial"] == 0
    assert m["projected_oracle_wear"] <= m["teacher"]["wear"] < m["baseline"]["wear"]
    assert m["teacher"]["wear"] - m["projected_oracle_wear"] == pytest.approx(m["handout_gap"])
    df, (nodes, names) = decisions(r, starts)
    assert set(df.expert) == {HOLD, START, CONTINUE}
    assert (df.expert == START).sum() == 2
    assert df.loc[df.choice, ["hold_wear", "start_charge_wear"]].notna().all().all()
    assert df.loc[df.charging == 1, ["hold_wear", "start_charge_wear"]].isna().all().all()
    assert df.loc[df.charging == 1, "continue_wear"].notna().all()
    assert nodes.shape == (60, 8, len(NODE))
    assert names[0, 0] == "driver-0"
    # At a fixed prefix the later visit time can affect labels but never features.
    r.end[:] = 480
    future, _ = decisions(r, starts)
    np.testing.assert_array_equal(
        df[df.tick == 0][list(FEATURES)], future[future.tick == 0][list(FEATURES)]
    )
    assert not set(FEATURES) & {
        "expert",
        "pack",
        "visit",
        "target",
        "end",
        "seed",
        "choice",
        "tick",
    }


def test_service_before_cost_on_every_seed():
    base = dict(failed=2, partial=2, wear=1.0)
    better = dict(base, wear=0.9)
    for metric in ["failed", "partial"]:
        worse = dict(base, wear=0.1)
        worse[metric] += 1
        assert not admissible(base, worse)
        assert (
            select(
                [
                    dict(baseline=base, gbt=better, gnn=worse),
                    dict(baseline=base, gbt=better, gnn=better),
                ]
            )
            == "gbt"
        )
    assert select([dict(baseline=base, gbt=better, gnn=better)]) == "gbt"
    assert select([dict(baseline=base, gbt=worse, gnn=worse)]) == "baseline"
    values = np.array(
        [[[1.0, 0.1], [2.0, 0.1]], [[1.0, 0.2], [2.0, 0.1]], [[1.0, 0.1], [2.0, 0.1]]]
    )
    assert choose(values, np.array([6, 6, 5]), np.full(3, 4)).tolist() == [HOLD, START, START]


def test_conflicts_and_partition_check(tmp_path):
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame(np.ones((3, len(FEATURES))), columns=FEATURES)
    df["choice"] = True
    df["expert"] = [0, 0, 1]
    assert conflicts(df) == dict(
        rows=3, bins=1, repeated=1, mixed=1, conflicting_rows=3, minority=1
    )
    folder = tmp_path / "seed=50000"
    folder.mkdir()
    (folder / "dataset.json").write_text(
        json.dumps(dict(settings=asdict(Settings(50000)), split="development"))
    )
    with pytest.raises(ValueError, match="seed partition"):
        read(folder, "development")


def test_graph_is_permutation_invariant_and_attributes_live_neighbours():
    torch = pytest.importorskip("torch")
    pytest.importorskip("torch_geometric")
    torch.manual_seed(101)
    g = GraphValues()
    g.model = graph_net()
    g.mean = np.zeros(len(FEATURES), np.float32)
    g.std = np.ones_like(g.mean)
    x = np.ones((1, len(FEATURES)), np.float32)
    nodes = np.zeros((1, 8, len(NODE)), np.float32)
    nodes[0, :2] = [[1, 20, 1, 0, 1, 0], [0, 3, 1, 2, 4, 1]]
    a, c = g.predict(x, nodes, True)
    b, _ = g.predict(x, nodes[:, ::-1].copy())
    np.testing.assert_allclose(a, b, atol=1e-7)
    assert a.shape == (1, 3, 2)
    why = explain(c, [["driver", "station"] + [""] * 6])[0]
    assert set(why["neighbours"]) == {"driver", "station"}
