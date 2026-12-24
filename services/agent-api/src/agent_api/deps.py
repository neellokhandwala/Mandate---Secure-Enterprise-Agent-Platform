"""FastAPI dependencies: authentication and role guards.

A request is authenticated by either a bearer token (API clients) or the httpOnly session cookie (browser).
Cookie-authenticated requests that change state must carry the `X-Mandate-CSRF: 1` header; a cross-site form or
image cannot set custom headers, and a cross-site fetch that sets one is blocked by the browser's CORS preflight.
The cookie is also SameSite=Strict, so this is defense in depth.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mandate_common.auth import AuthError, Principal, decode_token
from mandate_common.domain import Role
from mandate_common.settings import get_settings
from sqlalchemy import text

from agent_api.db import get_engine

CSRF_HEADER = "X-Mandate-CSRF"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_bearer = HTTPBearer(auto_error=False)
_UNAUTH = HTTPException(status.HTTP_401_UNAUTHORIZED, "not authenticated", headers={"WWW-Authenticate": "Bearer"})


async def current_principal(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    s = get_settings()
    if creds is not None and creds.scheme.lower() == "bearer":
        token = creds.credentials
    elif "authorization" in request.headers:
        raise _UNAUTH  # a non-bearer Authorization header is never silently replaced by the cookie
    else:
        token = request.cookies.get(s.session_cookie_name, "")
        if token and request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"missing {CSRF_HEADER} header")
    if not token:
        raise _UNAUTH
    try:
        p = decode_token(token)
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
    # Kept for identity propagation: the MCP server is called with the user's own token.
    request.state.token = token
    return p


CurrentUser = Annotated[Principal, Depends(current_principal)]


def user_token(request: Request, _: CurrentUser) -> str:
    """The authenticated caller's raw token (only after current_principal has validated it)."""
    return request.state.token


UserToken = Annotated[str, Depends(user_token)]


def require(check: Callable[[Principal], bool]) -> Callable[..., Coroutine[Any, Any, Principal]]:
    async def guard(p: CurrentUser) -> Principal:
        if not check(p):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")
        return p

    return guard


def require_roles(*roles: Role) -> Callable[..., Coroutine[Any, Any, Principal]]:
    return require(lambda p: p.role in roles)
