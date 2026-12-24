"""Authentication and admin user management.

Browsers use `POST /auth/login`, which sets an httpOnly, SameSite=Strict session cookie (the token is never exposed
to JavaScript). API clients and tests use the OAuth2 password flow at `POST /auth/token` and send a bearer token.
Both paths share credential checks and login throttling.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from mandate_common.audit import AuditEntry, append_audit
from mandate_common.auth import Principal, issue_token
from mandate_common.domain import GLOBAL_REGION, Region, Role
from mandate_common.passwords import hash_password, verify_password
from mandate_common.permissions import BUSINESS_ROLES, can_manage_users
from mandate_common.settings import get_settings
from mandate_common.tracing import current_trace_id
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text

from agent_api.db import get_engine
from agent_api.deps import CSRF_HEADER, CurrentUser, require

router = APIRouter(tags=["auth"])
admin_router = APIRouter(prefix="/admin", tags=["admin"])

# Verified against when the username does not exist, so timing does not reveal valid usernames.
_DUMMY_HASH = hash_password("dummy-password-for-timing")
MIN_PASSWORD_LENGTH = 12
INVALID_CREDENTIALS = "invalid username or password"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int
    user: dict[str, str]


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class SessionOut(BaseModel):
    user: dict[str, str]
    expires_in: int


class UserOut(BaseModel):
    user_id: str
    email: str
    display_name: str
    role: str
    region: str
    active: bool


def _check_password(value: str) -> str:
    if len(value) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if value.lower() == value or value.upper() == value or not re.search(r"\d", value):
        raise ValueError("password must mix upper and lower case letters and contain a digit")
    return value


class UserCreate(BaseModel):
    user_id: str = Field(pattern=r"^u_[a-z0-9_]{1,36}$")
    email: str = Field(pattern=r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$", max_length=200)
    display_name: str = Field(min_length=1, max_length=120)
    role: Role
    region: str
    password: str

    @field_validator("password")
    @classmethod
    def strong_password(cls, v: str) -> str:
        return _check_password(v)


class UserPatch(BaseModel):
    role: Role | None = None
    region: str | None = None
    active: bool | None = None


class PasswordReset(BaseModel):
    password: str

    @field_validator("password")
    @classmethod
    def strong_password(cls, v: str) -> str:
        return _check_password(v)


def _valid_region(role: str, region: str) -> bool:
    if role in BUSINESS_ROLES and role != Role.FINANCE_APPROVER:
        return region in {r.value for r in Region}
    return region in {r.value for r in Region} | {GLOBAL_REGION}


def _client_ip(request: Request) -> str:
    return (request.client.host if request.client else "unknown")[:64]


async def _audit_login(actor: str, role: str, decision: str, detail: str | None = None) -> None:
    s = get_settings()
    await append_audit(
        get_engine(),
        AuditEntry(
            source="agent-api",
            event="login",
            actor_id=actor[:40] or "-",
            actor_role=role,
            tenant_id=s.tenant_id,
            decision=decision,
            result_status="ok" if decision == "allowed" else "denied",
            trace_id=current_trace_id(),
            detail=detail,
        ),
    )


async def authenticate(username: str, password: str, ip: str) -> Principal:
    """Check credentials with per-user and per-IP throttling. Raises 401 or 429."""
    s = get_settings()
    username = username.strip().lower()
    since = datetime.now(UTC) - timedelta(minutes=s.login_window_minutes)
    engine = get_engine()
    async with engine.connect() as conn:
        user_failures, ip_failures = (
            await conn.execute(
                text(
                    "SELECT "
                    " (SELECT count(*) FROM app.login_attempts WHERE username=:u AND NOT success AND ts > GREATEST(:since,"
                    "   COALESCE((SELECT max(ts) FROM app.login_attempts WHERE username=:u AND success), :since))),"
                    " (SELECT count(*) FROM app.login_attempts WHERE ip=:ip AND NOT success AND ts > :since)"
                ),
                {"u": username, "ip": ip, "since": since},
            )
        ).one()
    if user_failures >= s.login_max_failures_per_user or ip_failures >= s.login_max_failures_per_ip:
        await _audit_login(username, "unknown", "denied", "throttled: too many failed attempts")
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many failed sign-in attempts; try again later",
            headers={"Retry-After": str(s.login_window_minutes * 60)},
        )
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT user_id, display_name, role, region, password_hash, active, tenant_id "
                    "FROM app.users WHERE (user_id=:u OR lower(email)=:u) AND tenant_id=:t"
                ),
                {"u": username, "t": s.tenant_id},
            )
        ).first()
    ok = verify_password(password, row.password_hash if row else _DUMMY_HASH)
    success = bool(row is not None and ok and row.active)
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO app.login_attempts (username, ip, success) VALUES (:u, :ip, :s)"),
            {"u": username[:200], "ip": ip, "s": success},
        )
        if success:
            await conn.execute(text("DELETE FROM app.login_attempts WHERE ts < now() - interval '1 day'"))
    if not success:
        await _audit_login(username, row.role if row else "unknown", "denied", "invalid credentials or inactive user")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_CREDENTIALS)
    p = Principal(
        sub=row.user_id, role=Role(row.role), region=row.region, tenant_id=row.tenant_id, name=row.display_name
    )
    await _audit_login(p.sub, p.role.value, "allowed")
    return p


def _user_dict(p: Principal) -> dict[str, str]:
    return {"user_id": p.sub, "name": p.name, "role": p.role.value, "region": p.region}


@router.post("/auth/token", response_model=TokenResponse)
async def token(request: Request, form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> TokenResponse:
    """OAuth2 password flow for API clients. Browsers should use /auth/login."""
    p = await authenticate(form.username, form.password, _client_ip(request))
    return TokenResponse(
        access_token=issue_token(p), expires_in=get_settings().jwt_ttl_minutes * 60, user=_user_dict(p)
    )


@router.post("/auth/login", response_model=SessionOut)
async def login(body: LoginIn, request: Request, response: Response) -> SessionOut:
    """Browser sign-in: sets an httpOnly SameSite=Strict session cookie."""
    s = get_settings()
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"missing {CSRF_HEADER} header")
    p = await authenticate(body.username, body.password, _client_ip(request))
    response.set_cookie(
        s.session_cookie_name,
        issue_token(p),
        max_age=s.jwt_ttl_minutes * 60,
        httponly=True,
        secure=s.session_cookie_secure,
        samesite="strict",
        path="/",
    )
    return SessionOut(user=_user_dict(p), expires_in=s.jwt_ttl_minutes * 60)


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, response: Response) -> Response:
    s = get_settings()
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"missing {CSRF_HEADER} header")
    response.delete_cookie(
        s.session_cookie_name, path="/", secure=s.session_cookie_secure, httponly=True, samesite="strict"
    )
    response.status_code = 204
    return response


@router.get("/auth/me")
async def me(p: CurrentUser) -> dict[str, str]:
    return {**_user_dict(p), "tenant_id": p.tenant_id}


AdminUser = Annotated[Principal, Depends(require(can_manage_users))]
USER_COLS = "user_id, email, display_name, role, region, active"
INSERT_USER = (
    "INSERT INTO app.users (user_id, email, display_name, role, region, password_hash, tenant_id) "  # noqa: S608
    f"VALUES (:u, lower(:e), :n, :r, :g, :h, :t) RETURNING {USER_COLS}"
)


async def _audit_admin(admin: Principal, event: str, args: dict) -> None:
    await append_audit(
        get_engine(),
        AuditEntry(
            source="agent-api",
            event=event,
            actor_id=admin.sub,
            actor_role=admin.role.value,
            tenant_id=admin.tenant_id,
            args=args,
            decision="allowed",
            result_status="ok",
            trace_id=current_trace_id(),
        ),
    )


@admin_router.get("/users", response_model=list[UserOut])
async def list_users(admin: AdminUser) -> list[UserOut]:
    async with get_engine().connect() as conn:
        rows = (
            (
                await conn.execute(
                    text(f"SELECT {USER_COLS} FROM app.users WHERE tenant_id=:t ORDER BY user_id"),  # noqa: S608
                    {"t": admin.tenant_id},
                )
            )
            .mappings()
            .all()
        )
    return [UserOut(**r) for r in rows]


@admin_router.post("/users", response_model=UserOut, status_code=201)
async def create_user(body: UserCreate, admin: AdminUser) -> UserOut:
    if not _valid_region(body.role.value, body.region):
        raise HTTPException(422, "region is not valid for this role")
    async with get_engine().begin() as conn:
        exists = (
            await conn.execute(
                text("SELECT 1 FROM app.users WHERE user_id=:u OR lower(email)=lower(:e)"),
                {"u": body.user_id, "e": body.email},
            )
        ).first()
        if exists:
            raise HTTPException(409, "a user with this id or email already exists")
        row = (
            (
                await conn.execute(
                    text(INSERT_USER),
                    {
                        "u": body.user_id,
                        "e": body.email,
                        "n": body.display_name,
                        "r": body.role.value,
                        "g": body.region,
                        "h": hash_password(body.password),
                        "t": admin.tenant_id,
                    },
                )
            )
            .mappings()
            .one()
        )
    await _audit_admin(admin, "user_created", {"user_id": body.user_id, "role": body.role.value, "region": body.region})
    return UserOut(**row)


@admin_router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(user_id: str, patch: UserPatch, admin: AdminUser) -> UserOut:
    if user_id == admin.sub:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "admins cannot change their own account")
    changes = patch.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "nothing to change")
    if "role" in changes:
        changes["role"] = changes["role"].value
    async with get_engine().begin() as conn:
        current = (
            await conn.execute(
                text("SELECT role, region FROM app.users WHERE user_id=:u AND tenant_id=:t"),
                {"u": user_id, "t": admin.tenant_id},
            )
        ).first()
        if current is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "user not found")
        role, region = changes.get("role", current.role), changes.get("region", current.region)
        if not _valid_region(role, region):
            raise HTTPException(422, "unknown region or region not valid for this role")
        sets = ", ".join(f"{k} = :{k}" for k in changes)  # keys come from the UserPatch model, not user input
        row = (
            (
                await conn.execute(
                    text(f"UPDATE app.users SET {sets} WHERE user_id=:u AND tenant_id=:t RETURNING {USER_COLS}"),  # noqa: S608
                    {**changes, "u": user_id, "t": admin.tenant_id},
                )
            )
            .mappings()
            .one()
        )
    await _audit_admin(admin, "user_updated", {"user_id": user_id, **changes})
    return UserOut(**row)


@admin_router.post("/users/{user_id}/password", status_code=204)
async def reset_password(user_id: str, body: PasswordReset, admin: AdminUser) -> Response:
    if user_id == admin.sub:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "admins cannot change their own account")
    async with get_engine().begin() as conn:
        row = (
            await conn.execute(
                text("UPDATE app.users SET password_hash=:h WHERE user_id=:u AND tenant_id=:t RETURNING user_id"),
                {"h": hash_password(body.password), "u": user_id, "t": admin.tenant_id},
            )
        ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "user not found")
    await _audit_admin(admin, "password_reset", {"user_id": user_id})
    return Response(status_code=204)
