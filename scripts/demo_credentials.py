"""Print demo login passwords for some identities (demo only; uses BG_AUTH_SECRET).

python scripts/demo_credentials.py DRV000001 STN0012
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bg.api.auth import company_password, demo_password  # noqa: E402

for who in sys.argv[1:] or ["DRV000001", "STN0012"]:
    print(f"{who}\t{demo_password(who)}")
print(f"company\t{company_password()}")
