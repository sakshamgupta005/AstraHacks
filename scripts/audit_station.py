"""Run the opt-in station audit on a local JSON export."""

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path


def synthetic_log():
    """Generate complete, explicitly synthetic observations for a stationary demand example."""
    from bg.audit.schema import AuditLog, ChargeSession, Handout, PackSample, ReadySample

    begin = datetime(2027, 2, 1, tzinfo=UTC)
    end = begin + timedelta(days=4)
    samples = []
    ready = []
    for slot in range(4 * 48 + 1):
        at = begin + timedelta(minutes=30 * slot)
        hour = at.hour + at.minute / 60
        charging_pack_soc = min(100, 40 + max(0, hour - 6) * 30) if hour < 12 else 40
        samples.extend(
            PackSample(at=at, pack_id=f"shelf-{i}", soc_pct=100, on_site=True) for i in range(1, 5)
        )
        samples.append(
            PackSample(
                at=at, pack_id="daily", soc_pct=charging_pack_soc, on_site=hour < 12 or hour >= 18
            )
        )
        ready.append(ReadySample(at=at, packs=5 if 8 <= hour < 12 else 4))
    charges, handouts = [], []
    for day in range(4):
        date = begin + timedelta(days=day)
        charges.append(
            ChargeSession(
                pack_id="daily",
                start=date + timedelta(hours=6),
                end=date + timedelta(hours=8),
                start_soc_pct=40,
                end_soc_pct=100,
                temp_c=25,
                age_days=365 + day,
            )
        )
        handouts.append(Handout(at=date + timedelta(hours=12), pack_id="daily"))
    return AuditLog(
        station_id="synthetic",
        started_at=begin,
        ended_at=end,
        chargers=3,
        samples=samples,
        ready=ready,
        charges=charges,
        handouts=handouts,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, nargs="?", help="JSON station audit log")
    parser.add_argument("--enable-audit", action="store_true", help="enable the read-only audit")
    parser.add_argument(
        "--synthetic-example", action="store_true", help="run the synthetic example"
    )
    parser.add_argument("--schema", action="store_true", help="print the JSON input schema")
    args = parser.parse_args()
    if not args.enable_audit:
        parser.error("pass --enable-audit to run the read-only audit")
    if sum((args.synthetic_example, args.schema, args.log is not None)) != 1:
        parser.error("choose one input: a log path, --synthetic-example, or --schema")

    from bg.audit.schema import AuditLog

    if args.schema:
        print(json.dumps(AuditLog.model_json_schema(), indent=2))
        return

    from pydantic import ValidationError

    from bg.audit.replay import audit
    from bg.common.config import load_params

    try:
        log = (
            synthetic_log()
            if args.synthetic_example
            else AuditLog.model_validate_json(args.log.read_text(encoding="utf-8"))
        )
    except OSError as error:
        parser.error(str(error))
    except ValidationError as error:
        report = {
            "bucket": "can't tell",
            "conservative_soh_points": None,
            "central_soh_points": None,
            "reasons": [
                ".".join(map(str, issue["loc"])) + " — " + issue["msg"]
                for issue in error.errors(include_input=False)
            ],
        }
    else:
        report = audit(log, load_params())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
