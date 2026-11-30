"""Token helpers. The gateway never verifies or issues tokens: the payments service does that
(roles are read from its database on every request). We only read the claims, AFTER payments has
accepted the token, to get a stable per-user key for the saved risk band."""
from __future__ import annotations

import base64
import json
from typing import Optional

from fastapi import Request


def bearer_token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization", "")
    parts = header.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def decode_claims(token: str) -> dict:
    """Unverified read of the JWT payload. Never trust it for access control."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload.encode()))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def user_key(claims: dict) -> Optional[str]:
    key = claims.get("uid", claims.get("sub"))
    return str(key) if key not in (None, "") else None
