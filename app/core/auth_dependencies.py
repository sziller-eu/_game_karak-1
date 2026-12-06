from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from fastapi import Header, HTTPException, Request, status
from jose import jwt

from app.core.lan_config import is_local_client_host


AUTH_BIT_ADMIN = 5
AUTH_BIT_REGISTERED = 1
Claims = dict[str, Any]
PolicyDependency = Callable[..., Any]


def require_local_server_request(request: Request) -> None:
    """Restrict server-machine controls to direct loopback requests."""

    client_host = request.client.host if request.client else None
    if not is_local_client_host(client_host):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This server control is available only on the Karak server machine.",
        )


try:
    from shmc_auth_client import (  # type: ignore
        require_project_admin_claims as _shmc_require_project_admin_claims,
    )
    from shmc_auth_client import (  # type: ignore
        require_registered_project_or_api_key_access as _shmc_require_registered_project_or_api_key_access,
    )
except ImportError:
    _shmc_require_project_admin_claims = None
    _shmc_require_registered_project_or_api_key_access = None


def require_registered_project_or_api_key_access(project_code: str) -> PolicyDependency:
    if _shmc_require_registered_project_or_api_key_access is not None:
        return _shmc_require_registered_project_or_api_key_access(project_code)
    return _require_local_dev_project_access(project_code)


def require_project_admin_claims(project_code: str) -> PolicyDependency:
    if _shmc_require_project_admin_claims is not None:
        return _shmc_require_project_admin_claims(project_code)
    return _require_local_dev_project_access(project_code, require_admin=True)


def _require_local_dev_project_access(project_code: str, *, require_admin: bool = False) -> PolicyDependency:
    required_project = _normalized_project_code(project_code)

    async def dependency(authorization: str | None = Header(default=None)) -> Claims:
        claims = _verified_local_dev_claims(authorization)
        auth_code = _auth_code(claims)
        projects = _projects(claims)
        if not _has_auth_bit(auth_code, AUTH_BIT_REGISTERED):
            _authorization_failed(f"auth_code bit {AUTH_BIT_REGISTERED} required.")
        if require_admin and not _has_auth_bit(auth_code, AUTH_BIT_ADMIN):
            _authorization_failed(f"auth_code bit {AUTH_BIT_ADMIN} required.")
        if required_project not in projects:
            _authorization_failed(f"{required_project} project access required.")
        return claims

    return dependency


def _verified_local_dev_claims(authorization: str | None) -> Claims:
    if (os.getenv("AUTH_JWT_ALGORITHM") or "").strip().upper() != "HS256":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SHMC authentication client is not installed and local development auth is not enabled.",
        )
    token = _extract_bearer_token(authorization)
    secret = os.getenv("AUTH_JWT_SECRET") or os.getenv("AUTH_SECRET_KEY")
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local development JWT secret is not configured.",
        )
    try:
        return jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer=os.getenv("AUTH_ISSUER") or os.getenv("AUTH_JWT_ISSUER"),
            audience=os.getenv("AUTH_AUDIENCE") or os.getenv("AUTH_JWT_AUDIENCE"),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    scheme, sep, token = authorization.partition(" ")
    if not sep or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token.strip()


def _normalized_project_code(project_code: str) -> str:
    normalized = str(project_code or "").strip().upper()
    if not normalized:
        raise ValueError("project_code must be non-empty.")
    return normalized


def _auth_code(claims: Claims) -> int:
    try:
        return int(claims.get("auth_code") or claims.get("auth_level") or 0)
    except (TypeError, ValueError):
        return 0


def _projects(claims: Claims) -> set[str]:
    raw_projects = claims.get("projects") or []
    if isinstance(raw_projects, str):
        raw_projects = [raw_projects]
    try:
        return {str(project).strip().upper() for project in raw_projects if str(project).strip()}
    except TypeError:
        return set()


def _has_auth_bit(auth_code: int, bit_index: int) -> bool:
    return (auth_code & (1 << bit_index)) != 0


def _authorization_failed(detail: str) -> None:
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
