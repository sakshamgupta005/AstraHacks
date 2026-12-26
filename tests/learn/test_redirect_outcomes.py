import pytest

from bg.learn.redirect_outcomes import LookaheadOutcomes


def test_decline_does_not_cancel_previous_acceptance():
    outcomes = LookaheadOutcomes()
    first = outcomes.record_offer(2, 7, 10.0, 30.0, accepted=True)
    second = outcomes.record_offer(2, 8, 15.0, 35.0, accepted=False)

    outcomes.observe_swap(2, 7, 20.0)

    assert first == {
        "target": 7,
        "offered_at": 10.0,
        "expires_at": 30.0,
        "status": "swap_at_target",
        "observed_at": 20.0,
        "observed_station": 7,
        "target_arrival_at": 20.0,
    }
    assert second["status"] == "declined"
    assert outcomes.counts() == {
        "pending": 0,
        "declined": 1,
        "swap_at_target": 1,
        "swap_elsewhere": 0,
        "no_swap_observed": 0,
        "superseded": 0,
    }


@pytest.mark.parametrize("at", [10.0, 30.0])
def test_first_swap_at_inclusive_window_boundary_is_used_once(at):
    outcomes = LookaheadOutcomes()
    offer = outcomes.record_offer(2, 7, 10.0, 30.0, accepted=True)
    outcomes.observe_swap(2, 7, 9.0)
    outcomes.observe_swap(1, 7, at)
    outcomes.expire(at)
    assert offer["status"] == "pending"

    outcomes.observe_swap(2, 8, at)
    outcomes.observe_swap(2, 8, at)  # Second pack callback on the same visit.
    outcomes.observe_swap(2, 7, at)

    assert offer["status"] == "swap_elsewhere"
    assert offer["observed_station"] == 8
    assert outcomes.counts()["swap_elsewhere"] == 1
    assert outcomes.counts()["swap_at_target"] == 0


def test_expiry_only_closes_passed_windows():
    outcomes = LookaheadOutcomes()
    first = outcomes.record_offer(1, 7, 10.0, 30.0, accepted=True)
    second = outcomes.record_offer(2, 7, 12.0, 32.0, accepted=True)

    outcomes.expire(30.0)
    assert outcomes.counts()["pending"] == 2

    outcomes.expire(31.0)
    outcomes.observe_swap(1, 7, 31.0)
    assert first["status"] == "no_swap_observed"
    assert "observed_station" not in first
    assert second["status"] == "pending"

    outcomes.observe_swap(2, 7, 33.0)
    assert second["status"] == "no_swap_observed"
    assert outcomes.counts()["no_swap_observed"] == 2


def test_newer_acceptance_censors_an_unfinished_offer():
    outcomes = LookaheadOutcomes()
    first = outcomes.record_offer(2, 7, 10.0, 30.0, accepted=True)
    second = outcomes.record_offer(2, 8, 15.0, 35.0, accepted=True)
    older = outcomes.record_offer(2, 9, 12.0, 32.0, accepted=True)

    outcomes.observe_swap(2, 7, 14.0)
    assert first["status"] == older["status"] == "superseded"
    assert second["status"] == "pending"

    outcomes.observe_swap(2, 8, 16.0)
    assert second["status"] == "swap_at_target"
    assert outcomes.counts()["superseded"] == 2


def test_new_offer_after_expiry_records_no_observed_swap_for_old_offer():
    outcomes = LookaheadOutcomes()
    first = outcomes.record_offer(2, 7, 10.0, 30.0, accepted=True)
    second = outcomes.record_offer(2, 8, 31.0, 35.0, accepted=True)

    assert first["status"] == "no_swap_observed"
    assert second["status"] == "pending"
    assert outcomes.counts()["pending"] == 1
    assert outcomes.counts()["no_swap_observed"] == 1


def test_invalid_observation_window_leaves_existing_record_intact():
    outcomes = LookaheadOutcomes()
    first = outcomes.record_offer(2, 7, 10.0, 30.0, accepted=True)

    with pytest.raises(ValueError, match="observation window"):
        outcomes.record_offer(2, 8, 20.0, 19.0, accepted=True)

    assert first["status"] == "pending"
    assert outcomes.counts()["pending"] == 1


def test_reported_target_visit_releases_expected_load_and_retains_actual_swap_outcome():
    outcomes = LookaheadOutcomes()
    record = outcomes.record_offer(2, 7, 10.0, 30.0, accepted=True, expected_at=20.0, packs=2)
    outcomes.observe_target_visit(2, 8, 15.0)
    assert list(outcomes.pending_arrivals()) == [(7, 20.0, 2)]

    outcomes.observe_target_visit(2, 7, 20.0)
    outcomes.observe_target_visit(2, 7, 21.0)

    assert list(outcomes.pending_arrivals()) == []
    assert record["status"] == "pending"

    outcomes.observe_swap(2, 8, 24.0)
    assert record["target_arrival_at"] == 20.0
    assert record["status"] == "swap_elsewhere"
