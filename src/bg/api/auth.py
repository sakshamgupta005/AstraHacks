"""Role-based API keys: header `X-API-Key`, roles shop / driver / company.

Keys come from `BG_API_KEYS` ("key:role,key:role,..."). Without it the demo keys below are
used: fine for a local demo, never for anything real. `company` may call every view.
"""

from __future__ import annotations

import os
from functools import cache

from fastapi import Depends, HTTPException, Security
from fastapi.security import APIKeyHeader

ROLES = ("shop", "driver", "company")
DEMO_KEYS = "demo-shop:shop,demo-driver:driver,demo-company:company"

_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="role-based API key")


@cache
def keys() -> dict[str, str]:
    out = {}
    for item in os.environ.get("BG_API_KEYS", DEMO_KEYS).split(","):
        key, _, role = item.strip().partition(":")
        if key and role in ROLES:
            out[key] = role
    return out


def require(*roles: str):
    """Dependency: the caller's role, if it is one of `roles` (company always allowed)."""

    def dep(key: str | None = Security(_header)) -> str:
        role = keys().get(key or "")
        if role is None:
            raise HTTPException(401, "missing or unknown X-API-Key")
        if role != "company" and role not in roles:
            raise HTTPException(403, f"role {role} cannot use this view")
        return role

    return Depends(dep)
