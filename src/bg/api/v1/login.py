"""Demo login: each driver and shop has its own credentials; returns a scoped token.

Production plugs into Battery Smart's existing phone + OTP login instead (see bg.api.auth).
"""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from bg.api.auth import TOKEN_TTL_S, company_password, demo_password, issue_token

router = APIRouter(prefix="/v1/auth", tags=["v1: auth"])


class LoginIn(BaseModel):
    user: str  # a driver_id, a station_id, or "company"
    password: str


@router.post("/login", summary="Demo login: driver_id / station_id / company")
async def login(body: LoginIn, request: Request) -> dict[str, Any]:
    pg = request.app.state.pg
    if body.user == "company":
        role, subject, want = "company", None, company_password()
    elif await pg.fetchval("SELECT 1 FROM drivers WHERE driver_id = $1", body.user):
        role, subject, want = "driver", body.user, demo_password(body.user)
    elif await pg.fetchval("SELECT 1 FROM stations WHERE station_id = $1", body.user):
        role, subject, want = "shop", body.user, demo_password(body.user)
    else:
        raise HTTPException(401, "unknown user or wrong password")
    if not hmac.compare_digest(body.password, want):
        raise HTTPException(401, "unknown user or wrong password")
    return {
        "token": issue_token(role, subject),
        "role": role,
        "subject": subject,
        "expires_in_s": TOKEN_TTL_S,
        "use": "send as X-API-Key",
    }
