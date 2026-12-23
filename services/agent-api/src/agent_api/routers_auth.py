"""Authentication (OAuth2 password flow for the demo) and admin user management."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from mandate_common.audit import AuditEntry, append_audit
from mandate_common.auth import Principal, issue_token
from mandate_common.domain import GLOBAL_REGION, Region, Role
from mandate_common.passwords import hash_password, verify_password
from mandate_common.permissions import can_manage_users
from mandate_common.settings import get_settings
from mandate_common.tracing import current_trace_id
from pydantic import BaseModel
from sqlalchemy import text

from agent_api.db import get_engine
from agent_api.deps import CurrentUser, require

router = APIRouter(tags=["auth"])
admin_router = APIRouter(prefix="/admin", tags=["admin"])

# Verified against when the username does not exist, so timing does not reveal valid usernames.
_DUMMY_HASH = hash_password("dummy-password-for-timing")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int
    user: dict[str, str]


class UserOut(BaseModel):
    user_id: str
    email: str
    display_name: str
    role: str
    region: str
    active: bool


class UserPatch(BaseModel):
    role: Role | None = None
    region: str | None = None
    active: bool | None = None


@router.post("/auth/token", response_model=TokenResponse)
async def login(form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> TokenResponse:
    s = get_settings()
    async with get_engine().connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT user_id, display_name, role, region, password_hash, active, tenant_id "
                    "FROM app.users WHERE (user_id=:u OR email=:u) AND tenant_id=:t"
                ),
                {"u": form.username.strip().lower(), "t": s.tenant_id},
            )
        ).first()
    ok = verify_password(form.password, row.password_hash if row else _DUMMY_HASH)
    if row is None or not ok or not row.active:
        await append_audit(
            get_engine(),
            AuditEntry(
                source="agent-api",
                event="login",
                actor_id=form.username.strip().lower()[:40] or "-",
                actor_role=row.role if row else "unknown",
                tenant_id=s.tenant_id,
                decision="denied",
                result_status="denied",
                trace_id=current_trace_id(),
                detail="invalid credentials or inactive user",
            ),
        )
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid username or password")
    p = Principal(
        sub=row.user_id, role=Role(row.role), region=row.region, tenant_id=row.tenant_id, name=row.display_name
    )
    await append_audit(
        get_engine(),
        AuditEntry(
            source="agent-api",
            event="login",
            actor_id=p.sub,
            actor_role=p.role.value,
            tenant_id=p.tenant_id,
            decision="allowed",
            result_status="ok",
            trace_id=current_trace_id(),
        ),
    )
    return TokenResponse(
        access_token=issue_token(p),
        expires_in=s.jwt_ttl_minutes * 60,
        user={"user_id": p.sub, "name": p.name, "role": p.role.value, "region": p.region},
    )


@router.get("/auth/me")
async def me(p: CurrentUser) -> dict[str, str]:
    return {"user_id": p.sub, "name": p.name, "role": p.role.value, "region": p.region, "tenant_id": p.tenant_id}


AdminUser = Annotated[Principal, Depends(require(can_manage_users))]


@admin_router.get("/users", response_model=list[UserOut])
async def list_users(admin: AdminUser) -> list[UserOut]:
    async with get_engine().connect() as conn:
        rows = (
            (
                await conn.execute(
                    text(
                        "SELECT user_id, email, display_name, role, region, active FROM app.users "
                        "WHERE tenant_id=:t ORDER BY user_id"
                    ),
                    {"t": admin.tenant_id},
                )
            )
            .mappings()
            .all()
        )
    return [UserOut(**r) for r in rows]


@admin_router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(user_id: str, patch: UserPatch, admin: AdminUser) -> UserOut:
    if user_id == admin.sub:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "admins cannot change their own account")
    valid_regions = {r.value for r in Region} | {GLOBAL_REGION}
    if patch.region is not None and patch.region not in valid_regions:
        raise HTTPException(422, "unknown region")
    changes = patch.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "nothing to change")
    if "role" in changes:
        changes["role"] = changes["role"].value
    sets = ", ".join(f"{k} = :{k}" for k in changes)  # keys come from the UserPatch model, not user input
    async with get_engine().begin() as conn:
        row = (
            (
                await conn.execute(
                    text(
                        f"UPDATE app.users SET {sets} WHERE user_id=:u AND tenant_id=:t "  # noqa: S608
                        "RETURNING user_id, email, display_name, role, region, active"
                    ),
                    {**changes, "u": user_id, "t": admin.tenant_id},
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "user not found")
    await append_audit(
        get_engine(),
        AuditEntry(
            source="agent-api",
            event="user_updated",
            actor_id=admin.sub,
            actor_role=admin.role.value,
            tenant_id=admin.tenant_id,
            args={"user_id": user_id, **changes},
            decision="allowed",
            result_status="ok",
            trace_id=current_trace_id(),
        ),
    )
    return UserOut(**row)
