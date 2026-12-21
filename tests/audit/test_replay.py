from datetime import UTC, datetime, timedelta

import pytest

from bg.audit.replay import _plan, audit
from bg.audit.schema import AuditLog, ChargeSession, Handout, PackSample, ReadySample
from bg.common.config import load_params

START = datetime(2027, 2, 1, tzinfo=UTC)


def _log() -> AuditLog:
    return AuditLog(
        station_id="synthetic",
        started_at=START,
        ended_at=START + timedelta(days=3),
        chargers=2,
        samples=[
            PackSample(
                at=START + timedelta(hours=23, minutes=45),
                pack_id="observed",
                soc_pct=90,
                on_site=True,
            ),
            PackSample(
                at=START + timedelta(hours=24, minutes=15),
                pack_id="observed",
                soc_pct=89,
                on_site=True,
            ),
            PackSample(
                at=START + timedelta(hours=24, minutes=30),
                pack_id="observed",
                soc_pct=89,
                on_site=False,
            ),
        ],
        ready=[ReadySample(at=START + timedelta(minutes=i * 15), packs=20) for i in range(289)],
        charges=[
            ChargeSession(
                pack_id="charged",
                start=START + timedelta(hours=36),
                end=START + timedelta(hours=37),
                start_soc_pct=35,
                end_soc_pct=100,
                temp_c=25,
                age_days=365,
            ),
        ],
        handouts=[
            Handout(
                at=START + timedelta(hours=hour), pack_id="charged" if hour == 42 else str(hour)
            )
            for hour in (6, 18, 42, 54)
        ],
    )


def test_read_only_observed_hours_and_estimators_split_at_utc_midnight():
    log = _log()
    before = log.model_dump_json()
    report = audit(log, load_params())

    assert log.model_dump_json() == before
    assert report["high_soc_hours_by_pack_day"]["observed"] == {
        "2027-02-01": 0.25,
        "2027-02-02": 0.25,
    }
    assert report["observed_hours_by_pack_day"]["observed"] == {
        "2027-02-01": 0.25,
        "2027-02-02": 0.5,
    }
    assert report["bucket"] == "clear saving"
    assert 0 < report["conservative_soh_points"] < report["central_soh_points"]


def test_future_handout_does_not_change_delay_but_can_refuse_the_whole_estimate():
    log = _log()
    shifted = log.handouts[2].model_copy(update={"at": START + timedelta(hours=37, minutes=20)})
    early_visit = log.model_copy(update={"handouts": [*log.handouts[:2], shifted, log.handouts[3]]})
    delay = timedelta(minutes=30)
    for candidate in (log, early_visit):
        assert _plan(
            candidate,
            candidate.charges,
            candidate.ready,
            sorted(h.at for h in candidate.handouts),
            delay,
        ) == [delay]

    report = audit(early_visit, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("miss a handout" in reason for reason in report["reasons"])


@pytest.mark.parametrize(
    "damage,reason",
    [("gap", "clock gap"), ("charger", "charger sessions"), ("demand", "Handout demand")],
)
def test_damaged_logs_withhold_both_estimates(damage, reason):
    log = _log()
    if damage == "gap":
        log.ready = log.ready[:10] + log.ready[16:]
    elif damage == "charger":
        log.charges = []
    else:
        log.handouts = log.handouts[2:]

    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any(reason in item for item in report["reasons"])


def test_busy_future_chargers_cause_refusal_instead_of_cherry_picking():
    log = _log()
    start = log.charges[0].end
    for pack in ("pack-2", "pack-3"):
        log.charges.append(
            log.charges[0].model_copy(
                update={
                    "pack_id": pack,
                    "start": start,
                    "end": start + timedelta(hours=1),
                }
            )
        )

    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("more chargers" in reason for reason in report["reasons"])
