"""The numbers sheet must match docs/claims.md (regenerate with scripts/numbers_sheet.py)."""

import subprocess
import sys


def test_numbers_sheet_matches_claims():
    r = subprocess.run([sys.executable, "scripts/numbers_sheet.py", "--check"], capture_output=True)
    assert r.returncode == 0, r.stdout.decode()
