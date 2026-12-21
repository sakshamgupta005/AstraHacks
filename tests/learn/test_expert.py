import numpy as np
import pytest

from bg.learn.expert import Order, optimise
from bg.learn.worlds import Settings


def test_two_stations_six_packs_four_steps():
    pytest.importorskip("ortools")
    # Two packs due together at step 3 at each shop. One more due at step 4.
    # A has one plug. B has two but shuts to new starts at step 2.
    orders = [Order(s, 0, d, 1, 1.0) for s in (0, 1) for d in (3, 3, 4)]
    opening = np.ones((4, 2), bool)
    opening[2:, 1] = False
    start = optimise(orders, [1, 2], opening, step=1)
    assert start.tolist() == [1, 2, 3, 0, 1, 1]
    assert all(t + job.duration <= job.deadline for t, job in zip(start, orders, strict=True))
    assert start.sum() == 8


def test_cannot_split_a_pair():
    pytest.importorskip("ortools")
    with pytest.raises(ValueError, match="INFEASIBLE"):
        optimise([Order(0, 0, 1, 1, 1.0)] * 2, [1], np.ones((4, 1), bool), step=1)


@pytest.mark.parametrize("seed", [43, 99, 1000, 1042, 49999, 50100, 60000, 69999, 70000, 400000])
def test_excluded_seed(seed):
    with pytest.raises(ValueError):
        Settings(seed)


def test_fixed_demand_and_minimum_inventory():
    assert Settings(100).packs == 8000
    assert Settings(50000, 10000).drivers == Settings(100).drivers
    with pytest.raises(ValueError):
        Settings(100, 5000)
