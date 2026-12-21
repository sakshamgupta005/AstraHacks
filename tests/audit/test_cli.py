import json
import subprocess
import sys


def test_audit_requires_explicit_enable_flag():
    process = subprocess.run(
        [sys.executable, "-m", "scripts.audit_station", "--synthetic-example"],
        capture_output=True,
        text=True,
        timeout=20,
    )

    assert process.returncode == 2
    assert "pass --enable-audit" in process.stderr


def test_audit_declines_invalid_input_without_writing_the_log(tmp_path):
    source = tmp_path / "logs.json"
    data = b'{"station_id": "test"}'
    source.write_bytes(data)
    result = subprocess.check_output(
        [sys.executable, "-m", "scripts.audit_station", "--enable-audit", str(source)],
        text=True,
        timeout=20,
    )

    report = json.loads(result)
    assert report["bucket"] == "can't tell"
    assert report["conservative_soh_points"] is None and report["central_soh_points"] is None
    assert any("charges" in reason for reason in report["reasons"])
    assert source.read_bytes() == data
