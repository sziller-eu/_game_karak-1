from __future__ import annotations

import os
import time

from jose import jwt


LOCAL_DEV_JWT_ENV_VAR = "KARAK_LOCAL_DEV_JWT"
LOCAL_DEV_SECRET = "shmc-local-dev-jwt-secret-not-for-production"


def local_dev_jwt_enabled() -> bool:
    return (os.getenv("AUTH_JWT_ALGORITHM") or "").strip().upper() == "HS256"


def ensure_local_dev_jwt() -> str:
    token = os.getenv(LOCAL_DEV_JWT_ENV_VAR)
    if token:
        return token

    if not local_dev_jwt_enabled():
        return ""

    secret = os.getenv("AUTH_JWT_SECRET") or LOCAL_DEV_SECRET
    issuer = os.getenv("AUTH_ISSUER") or "shmc-local-dev"
    audience = os.getenv("AUTH_AUDIENCE") or "shmc-api"

    now = int(time.time())
    token = jwt.encode(
        {
            "sub": "local-dev-user",
            "email": "local-dev@example.local",
            "username": "local-dev",
            "auth_code": 2,
            "auth_level": 2,
            "anonymous": False,
            "projects": ["KARAK"],
            "iat": now,
            "exp": now + 86400,
            "iss": issuer,
            "aud": audience,
        },
        secret,
        algorithm="HS256",
    )
    os.environ[LOCAL_DEV_JWT_ENV_VAR] = token
    return token
