"""Per-identity access: header `X-API-Key` holds a static key or a login token.

Every caller is a Principal (role, subject):
- driver: subject = driver_id. May only read or act as that driver.
- shop: subject = station_id. May only see that station.
- company: subject None. Sees everything.

Static keys come from `BG_API_KEYS` ("key:role[:subject],..."). Without it the demo keys
below are used. Logins (`POST /v1/auth/login`) return a signed token (HMAC-SHA256,
`BG_AUTH_SECRET`). Demo passwords are derived from the identity with the same secret
(`scripts/demo_credentials.py` prints them). This is a demo login only. In production
this plugs into Battery Smart's existing phone + OTP login; we do not build our own auth.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from functools import cache

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader

ROLES = ("shop", "driver", "company")
DEMO_KEYS = "demo-shop:shop:STN0012,demo-driver:driver:DRV000001,demo-company:company"
TOKEN_TTL_S = 12 * 3600

_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="API key or login token")


@dataclass(frozen=True)
class Principal:
    role: str
    subject: str | None = None


def _secret() -> bytes:
    return os.environ.get("BG_AUTH_SECRET", "demo-secret-not-for-production").encode()


@cache
def keys() -> dict[str, Principal]:
    out = {}
    for item in os.environ.get("BG_API_KEYS", DEMO_KEYS).split(","):
        key, role, subject = (item.strip().split(":") + ["", ""])[:3]
        if key and role in ROLES:
            out[key] = Principal(role, subject or None)
    return out


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()[:32]


def issue_token(role: str, subject: str | None, ttl_s: int = TOKEN_TTL_S) -> str:
    payload = f"{role}|{subject or ''}|{int(time.time()) + ttl_s}"
    enc = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    return f"t.{enc}.{_sign(payload)}"


def principal_for(key: str | None) -> Principal | None:
    if not key:
        return None
    if key in keys():
        return keys()[key]
    parts = key.split(".")
    if len(parts) != 3 or parts[0] != "t":
        return None
    try:
        payload = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).decode()
        role, subject, exp = payload.split("|")
    except (ValueError, UnicodeDecodeError):
        return None
    if not hmac.compare_digest(_sign(payload), parts[2]) or int(exp) < time.time():
        return None
    return Principal(role, subject or None) if role in ROLES else None


def demo_password(subject: str) -> str:
    """Demo-only per-identity password (DRV000001 and STN0012 each get their own)."""
    return hmac.new(_secret(), f"pw:{subject}".encode(), hashlib.sha256).hexdigest()[:10]


def company_password() -> str:
    return os.environ.get("BG_COMPANY_PASSWORD", "demo-company-pass")


def check_scope(pr: Principal, *, driver_id: str | None = None, station_id: str | None = None):
    if pr.role == "company":
        return
    if driver_id is not None and not (pr.role == "driver" and pr.subject == driver_id):
        raise HTTPException(403, "you can only access your own driver account")
    if station_id is not None and not (pr.role == "shop" and pr.subject == station_id):
        raise HTTPException(403, "you can only access your own station")


def require(*roles: str):
    """Dependency: the caller, if their role is in `roles` (company always allowed). A
    `{driver_id}` or `{station_id}` in the path must be the caller's own."""

    def dep(request: Request, key: str | None = Security(_header)) -> Principal:
        pr = principal_for(key)
        if pr is None:
            raise HTTPException(401, "missing, unknown or expired X-API-Key")
        if pr.role != "company" and pr.role not in roles:
            raise HTTPException(403, f"role {pr.role} cannot use this view")
        pp = request.path_params
        check_scope(pr, driver_id=pp.get("driver_id"), station_id=pp.get("station_id"))
        return pr

    return Depends(dep)
