"""Audit log viewer and tamper-evidence verification (auditor and admin only, read-only)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from mandate_common.audit import verify_chain
from mandate_common.auth import Principal
from mandate_common.permissions import can_view_audit
from sqlalchemy import text

from agent_api.db import get_engine
from agent_api.deps import require

router = APIRouter(prefix="/audit", tags=["audit"])
Auditor = Annotated[Principal, Depends(require(can_view_audit))]


@router.get("")
async def list_audit(
    p: Auditor,
    run_id: str | None = None,
    actor_id: str | None = None,
    tool: str | None = None,
    event: str | None = None,
    decision: str | None = None,
    before_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    filters = {"run_id": run_id, "actor_id": actor_id, "tool": tool, "event": event, "decision": decision}
    where = ["tenant_id = :t"] + [f"{k} = :{k}" for k, v in filters.items() if v is not None]
    params: dict[str, Any] = {"t": p.tenant_id, "lim": limit, **{k: v for k, v in filters.items() if v is not None}}
    if before_id is not None:
        where.append("id < :before")
        params["before"] = before_id
    cols = (
        "id, ts, source, event, actor_id, actor_role, run_id, trace_id, tool, args_json, decision, "
        "result_status, detail, prev_hash, row_hash"
    )
    cond = " AND ".join(where)  # built only from fixed column names; values are bound parameters
    sql = f"SELECT {cols} FROM app.audit_log WHERE {cond} ORDER BY id DESC LIMIT :lim"  # noqa: S608
    async with get_engine().connect() as conn:
        rows = [dict(r) for r in (await conn.execute(text(sql), params)).mappings()]
    return {"entries": rows, "next_before_id": rows[-1]["id"] if len(rows) == limit else None}


@router.get("/verify")
async def verify(_: Auditor) -> dict[str, Any]:
    """Recompute the hash chain from the first row; reports the first row that was modified or removed."""
    report = await verify_chain(get_engine())
    return {"ok": report.ok, "checked": report.checked, "first_bad_id": report.first_bad_id, "reason": report.reason}
