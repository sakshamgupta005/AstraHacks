from datetime import UTC, datetime, timedelta, timezone

import pytest

from bg.audit.replay import _plan, audit
from bg.audit.schema import AuditLog, ChargeSession, Handout, PackSample, ReadySample
from bg.common.config import load_params

START = datetime(2027, 2, 1, tzinfo=UTC)
IST = timezone(timedelta(hours=5, minutes=30))


def _cover_samples(pack_id: str, start_h: float, end_h: float, soc: float = 100.0):
    steps = int(round((end_h - start_h) * 2)) + 1
    return [
        PackSample(
            at=START + timedelta(hours=start_h) + timedelta(minutes=30 * i),
            pack_id=pack_id,
            soc_pct=soc,
            on_site=True,
        )
        for i in range(steps)
    ]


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
            # Cover the charged pack through its full high-charge interval (37:00-39:00).
            *_cover_samples("charged", 37, 39, soc=100),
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
                at=START + timedelta(hours=hour), pack_id="charged" if hour == 39 else str(hour)
            )
            for hour in (6, 18, 39, 54)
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
    at_early = START + timedelta(hours=37, minutes=20)
    shifted = log.handouts[2].model_copy(update={"at": at_early})
    samples = [s for s in log.samples if not (s.pack_id == "charged" and s.at > at_early)]
    early_visit = log.model_copy(
        update={"handouts": [*log.handouts[:2], shifted, log.handouts[3]], "samples": samples}
    )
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
        log.samples.extend(_cover_samples(pack, 38, 72, soc=100))

    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("more chargers" in reason for reason in report["reasons"])


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("conflict", ["soc", "on_site"])
def test_conflicting_pack_samples_refuse_regardless_of_order(index, conflict):
    log = _log()
    base = log.samples[0]
    update = {"soc_pct": 10} if conflict == "soc" else {"on_site": not base.on_site}
    dup = base.model_copy(update={**update, "at": base.at.astimezone(IST)})
    log.samples.insert(index, dup)

    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("Conflicting pack telemetry" in reason for reason in report["reasons"])


@pytest.mark.parametrize("index", [143, 144])
def test_conflicting_ready_readings_refuse_regardless_of_order(index):
    log = _log()
    dup = log.ready[143].model_copy(update={"packs": 0, "at": log.ready[143].at.astimezone(IST)})
    log.ready.insert(index, dup)

    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("Conflicting ready-stock" in reason for reason in report["reasons"])


def test_identical_duplicate_readings_across_timezones_leave_report_unchanged():
    clean = audit(_log(), load_params())
    log = _log()
    log.samples.insert(
        0, log.samples[0].model_copy(update={"at": log.samples[0].at.astimezone(IST)})
    )
    log.ready.insert(
        143, log.ready[143].model_copy(update={"at": log.ready[143].at.astimezone(IST)})
    )
    assert audit(log, load_params()) == clean


def test_disjoint_telemetry_pack_is_refused():
    log = _log()
    log.samples = [s for s in log.samples if s.pack_id != "charged"]

    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("every scored pack" in reason for reason in report["reasons"])


def test_mixed_covered_and_uncovered_scored_packs_refuse():
    log = _log()
    log.charges.append(
        log.charges[0].model_copy(
            update={
                "pack_id": "uncovered",
                "start": START + timedelta(hours=40),
                "end": START + timedelta(hours=41),
            }
        )
    )
    log.handouts.append(Handout(at=START + timedelta(hours=43), pack_id="uncovered"))

    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("every scored pack" in reason for reason in report["reasons"])


def test_low_telemetry_throughout_contradicts_high_charge():
    log = _log()
    log.samples = [
        s.model_copy(update={"soc_pct": 40}) if s.pack_id == "charged" else s for s in log.samples
    ]
    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("contradicts high charge" in reason for reason in report["reasons"])


@pytest.mark.parametrize("drop_min", [10, 20])
def test_mid_delay_drop_refuses_both_estimates(drop_min):
    log = _log()
    drop_at = START + timedelta(hours=37, minutes=drop_min)
    end = START + timedelta(hours=39)
    samples = [s for s in log.samples if not (s.pack_id == "charged" and s.at >= drop_at)]
    t = drop_at
    while t < end:
        samples.append(PackSample(at=t, pack_id="charged", soc_pct=40, on_site=True))
        t += timedelta(minutes=30)
    samples.append(PackSample(at=end, pack_id="charged", soc_pct=40, on_site=True))
    log.samples = samples
    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("contradicts high charge" in reason for reason in report["reasons"])


def test_mixed_station_with_one_contradictory_pack_refuses():
    log = _log()
    log.charges.append(
        log.charges[0].model_copy(
            update={
                "pack_id": "inconsistent",
                "start": START + timedelta(hours=40),
                "end": START + timedelta(hours=41),
            }
        )
    )
    log.handouts.append(Handout(at=START + timedelta(hours=43), pack_id="inconsistent"))
    log.samples.extend(_cover_samples("inconsistent", 41, 43, soc=40))

    report = audit(log, load_params())
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None
    assert report["central_soh_points"] is None
    assert any("contradicts high charge" in reason for reason in report["reasons"])


def test_drop_after_credited_interval_keeps_valid_saving():
    log = _log()
    drop_at = START + timedelta(hours=37, minutes=30)
    log.samples = [
        s.model_copy(update={"soc_pct": 40}) if (s.pack_id == "charged" and s.at >= drop_at) else s
        for s in log.samples
    ]
    report = audit(log, load_params())
    assert report["bucket"] == "clear saving"
    assert report["reasons"] == []
    assert 0 < report["conservative_soh_points"] < report["central_soh_points"]


@pytest.mark.parametrize(
    "high_s,expected",
    [
        (8999, "clear saving"),
        (9000, "clear saving"),
        (9001, "small saving"),
        (18000, "small saving"),
    ],
)
def test_clear_saving_ten_percent_cutoff_is_inclusive(high_s, expected):
    log = _log()
    end = START + timedelta(hours=37) + timedelta(seconds=high_s)
    log.handouts = [
        h.model_copy(update={"at": end}) if h.pack_id == "charged" else h for h in log.handouts
    ]
    samples = [s for s in log.samples if s.pack_id != "charged"]
    t = START + timedelta(hours=37)
    while t < end:
        samples.append(PackSample(at=t, pack_id="charged", soc_pct=100, on_site=True))
        t += timedelta(minutes=30)
    samples.append(PackSample(at=end, pack_id="charged", soc_pct=100, on_site=True))
    log.samples = samples

    report = audit(log, load_params())
    assert report["bucket"] == expected
    assert report["reasons"] == []
    assert 0 < report["conservative_soh_points"] < report["central_soh_points"]


def _with_early_charge(soc: float, only_early: bool) -> AuditLog:
    log = _log()
    early = log.charges[0].model_copy(
        update={
            "pack_id": "early",
            "start": START + timedelta(hours=4),
            "end": START + timedelta(hours=5),
        }
    )
    log.charges = [early] if only_early else [early, *log.charges]
    log.handouts[0] = log.handouts[0].model_copy(update={"pack_id": "early"})
    log.samples.extend(_cover_samples("early", 5, 6, soc=soc))
    return log


@pytest.mark.parametrize(
    "only_early,soc,expected,refused",
    [
        (False, 100, "small saving", False),
        (False, 40, "can't tell", True),
        (True, 100, "can't tell", False),
        (True, 40, "can't tell", True),
    ],
)
def test_undelayed_high_charge_end_rejects_low_telemetry(only_early, soc, expected, refused):
    report = audit(_with_early_charge(soc, only_early), load_params())
    assert report["bucket"] == expected
    if expected == "can't tell":
        assert report["conservative_soh_points"] is None
        assert report["central_soh_points"] is None
    if refused:
        assert any("contradicts high charge" in reason for reason in report["reasons"])
    elif expected == "small saving":
        assert report["reasons"] == []
        assert 0 < report["conservative_soh_points"] < report["central_soh_points"]
