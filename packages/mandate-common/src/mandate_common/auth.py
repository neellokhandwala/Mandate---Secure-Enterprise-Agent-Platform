"""JWT issuing and verification. agent-api issues tokens; mcp-server and agent-api verify them."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from pydantic import BaseModel, ValidationError

from mandate_common.domain import Role
from mandate_common.settings import Settings, get_settings

ALGORITHM = "HS256"
TokenType = Literal["access", "exec"]


class AuthError(Exception):
    """Raised for any invalid, expired or malformed token. Message is safe to show to clients."""


class Principal(BaseModel):
    sub: str
    role: Role
    region: str
    tenant_id: str
    name: str = ""
    typ: TokenType = "access"
    # Execution tokens only: the approval this token may execute, and who approved it.
    apr: str | None = None
    act: str | None = None


def issue_token(
    principal: Principal,
    ttl: timedelta | None = None,
    settings: Settings | None = None,
) -> str:
    s = settings or get_settings()
    secret = s.jwt_secret.get_secret_value()
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 characters")
    now = datetime.now(UTC)
    claims = {
        **principal.model_dump(exclude_none=True),
        "role": principal.role.value,
        "iss": s.jwt_issuer,
        "aud": s.jwt_audience,
        "iat": now,
        "nbf": now,
        "exp": now + (ttl or timedelta(minutes=s.jwt_ttl_minutes)),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def decode_token(token: str, settings: Settings | None = None) -> Principal:
    s = settings or get_settings()
    try:
        claims = jwt.decode(
            token,
            s.jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],
            audience=s.jwt_audience,
            issuer=s.jwt_issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("token expired") from exc
    except jwt.PyJWTError as exc:
        raise AuthError("invalid token") from exc
    try:
        principal = Principal.model_validate(claims)
    except ValidationError as exc:
        raise AuthError("invalid token claims") from exc
    if principal.tenant_id != s.tenant_id:
        raise AuthError("invalid tenant")
    return principal
