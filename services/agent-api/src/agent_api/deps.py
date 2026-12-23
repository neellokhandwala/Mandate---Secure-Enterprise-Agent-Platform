"""FastAPI dependencies: authentication and role guards."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mandate_common.auth import AuthError, Principal, decode_token
from mandate_common.domain import Role
from sqlalchemy import text

from agent_api.db import get_engine

_bearer = HTTPBearer(auto_error=False)
_UNAUTH = HTTPException(status.HTTP_401_UNAUTHORIZED, "not authenticated", headers={"WWW-Authenticate": "Bearer"})


async def current_principal(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if creds is None or creds.scheme.lower() != "bearer":
        raise _UNAUTH
    try:
        p = decode_token(creds.credentials)
    except AuthError as exc:
        raise _UNAUTH from exc
    if p.typ != "access":
        raise _UNAUTH  # execution tokens are only valid at the MCP server
    async with get_engine().connect() as conn:
        row = (
            await conn.execute(
                text("SELECT role, region, active FROM app.users WHERE user_id=:u AND tenant_id=:t"),
                {"u": p.sub, "t": p.tenant_id},
            )
        ).first()
    # Deactivated users or changed roles invalidate existing tokens immediately.
    if row is None or not row.active or row.role != p.role.value or row.region != p.region:
        raise _UNAUTH
    return p


CurrentUser = Annotated[Principal, Depends(current_principal)]


def require(check: Callable[[Principal], bool]) -> Callable[..., Coroutine[Any, Any, Principal]]:
    async def guard(p: CurrentUser) -> Principal:
        if not check(p):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")
        return p

    return guard


def require_roles(*roles: Role) -> Callable[..., Coroutine[Any, Any, Principal]]:
    return require(lambda p: p.role in roles)
