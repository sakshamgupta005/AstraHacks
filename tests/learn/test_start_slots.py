import numpy as np

from bg.learn.expert import Replay
from bg.learn.start_slots import evaluate_slots, teacher_requests
from bg.learn.validation import admissible


class FixedDelay:
    def __init__(self, slots):
        self.slots = slots

    def predict_slots(self, features, nodes):
        return np.full(len(features), self.slots)


def replay(*, low_stock=False, closed=False):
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
    jobs.extend(
        dict(
            pack=i,
            station=0,
            arrival=0,
            end=600,
            age=360.0,
            temp=25.0,
            soc=100.0,
            target=100.0,
            starts=[],
            visit=-1,
        )
        for i in range(2, 4)
    )
    snapshot = dict(hour=10.0, weather=25.0, p50=0, p90=int(low_stock), drivers=[])
    return Replay(
        dict(
            jobs=jobs,
            chargers=[2],
            ids=[1],
            coords=[[28.65, 77.22]],
            context=[[snapshot]] * 60,
            opens=[[not (closed and 120 <= t < 130)] for t in range(600)],
            stranded=0,
            failed=0,
        )
    )


def test_start_slot_executes_more_than_one_step_after_request():
    r = replay()
    score, log = evaluate_slots(r, FixedDelay(12))

    assert score["scheduled_over_five_minutes"] == 2
    assert [event["start_tick"] for event in log] == [120, 120]
    assert admissible(r.metrics(r.release), score)


def test_low_stock_can_advance_the_planned_start():
    r = replay(low_stock=True)
    _, log = evaluate_slots(r, FixedDelay(12))

    assert [event["scheduled_tick"] for event in log] == [120, 120]
    assert [event["start_tick"] for event in log] == [0, 0]


def test_closures_delay_execution_to_the_next_open_slot():
    _, log = evaluate_slots(replay(closed=True), FixedDelay(12))

    assert [event["start_tick"] for event in log] == [130, 130]


def test_teacher_supervision_uses_one_label_per_request_without_future_deadlines_as_features():
    r = replay()
    starts = np.array([120, 130, 600, 600])
    batch = teacher_requests(r, starts)
    r.end[:2] += 30
    later_deadline = teacher_requests(r, starts)

    assert batch.delay_slots.tolist() == [12, 13]
    np.testing.assert_array_equal(batch.features, later_deadline.features)
    np.testing.assert_array_equal(batch.nodes, later_deadline.nodes)
