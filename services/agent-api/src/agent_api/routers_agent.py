"""Chat (SSE), runs and approvals endpoints."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mandate_common.permissions import APPROVER_ROLES, has_business_access
from pydantic import BaseModel, Field
from sqlalchemy import text

from agent_api.agent.service import AgentService, ApprovalError, DecisionIn
from agent_api.deps import CurrentUser

router = APIRouter(tags=["agent"])
_bearer = HTTPBearer(auto_error=False)


def service(request: Request) -> AgentService:
    return request.app.state.agent


Svc = Annotated[AgentService, Depends(service)]


def raw_token(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> str:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not authenticated")
    return creds.credentials


Token = Annotated[str, Depends(raw_token)]


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post("/chat", response_class=StreamingResponse)
async def chat(body: ChatIn, p: CurrentUser, token: Token, svc: Svc) -> StreamingResponse:
    """Start a run and stream its steps as Server-Sent Events until it finishes or pauses for approval."""
    run_id, queue = await svc.start(p, token, body.message)

    async def gen() -> AsyncIterator[str]:
        yield sse("run", {"run_id": run_id, "llm_provider": svc.llm.provider, "llm_model": svc.llm.model})
        while (ev := await queue.get()) is not None:
            yield sse(ev["event"], ev)

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


RUN_COLS = (
    "run_id, user_id, user_role, request, intent, status, answer, approval_id, llm_provider, llm_model, "
    "prompt_version, tool_calls, input_tokens, output_tokens, est_cost_usd, latency_ms, trace_id, error, "
    "created_at, updated_at"
)


@router.get("/runs")
async def list_runs(p: CurrentUser, svc: Svc, limit: int = 50) -> list[dict[str, Any]]:
    async with svc.engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    f"SELECT {RUN_COLS} FROM app.runs WHERE tenant_id=:t AND user_id=:u "  # noqa: S608
                    "ORDER BY created_at DESC LIMIT :l"
                ),
                {"t": p.tenant_id, "u": p.sub, "l": min(limit, 200)},
            )
        ).mappings()
        return [dict(r) for r in rows]


@router.get("/runs/{run_id}")
async def get_run(run_id: str, p: CurrentUser, svc: Svc) -> dict[str, Any]:
    async with svc.engine.connect() as conn:
        run = (
            (
                await conn.execute(
                    text(f"SELECT {RUN_COLS} FROM app.runs WHERE run_id=:r AND tenant_id=:t"),  # noqa: S608
                    {"r": run_id, "t": p.tenant_id},
                )
            )
            .mappings()
            .first()
        )
        if run is None:
            raise HTTPException(404, "run not found")
        req = None
        if run["approval_id"]:
            req = (
                (
                    await conn.execute(
                        text("SELECT * FROM app.approval_requests WHERE approval_id=:a"), {"a": run["approval_id"]}
                    )
                )
                .mappings()
                .first()
            )
        allowed = run["user_id"] == p.sub or (
            req is not None and p.role in APPROVER_ROLES and AgentService.can_view_request(p, dict(req))
        )
        if not allowed:
            raise HTTPException(404, "run not found")
        events = (
            (
                await conn.execute(
                    text("SELECT id, ts, kind, name, latency_ms, data FROM app.run_events WHERE run_id=:r ORDER BY id"),
                    {"r": run_id},
                )
            )
            .mappings()
            .all()
        )
    return {"run": dict(run), "events": [dict(e) for e in events], "approval": dict(req) if req else None}


@router.get("/approvals")
async def list_approvals(p: CurrentUser, svc: Svc, status_filter: str = "pending") -> list[dict[str, Any]]:
    """Inbox: requests this user may decide (approvers) plus the user's own requests."""
    if not has_business_access(p):
        raise HTTPException(403, "forbidden")
    async with svc.engine.connect() as conn:
        rows = (
            (
                await conn.execute(
                    text(
                        "SELECT approval_id, run_id, requester_id, requester_role, requester_region, status, actions, summary, "
                        "created_at, decided_at, decided_by FROM app.approval_requests WHERE tenant_id=:t AND status=:s "
                        "ORDER BY created_at DESC LIMIT 200"
                    ),
                    {"t": p.tenant_id, "s": status_filter},
                )
            )
            .mappings()
            .all()
        )
    out = []
    for r in rows:
        r = dict(r)
        mine = r["requester_id"] == p.sub
        if not mine and not (p.role in APPROVER_ROLES and AgentService.can_view_request(p, r)):
            continue
        out.append(
            {
                **{k: v for k, v in r.items() if k != "actions"},
                "action_count": len(r["actions"]),
                "is_mine": mine,
                "can_decide": (not mine) and p.role in APPROVER_ROLES,
            }
        )
    return out


@router.get("/approvals/{approval_id}")
async def get_approval(approval_id: str, p: CurrentUser, token: Token, svc: Svc) -> dict[str, Any]:
    try:
        req = await svc._load_request(approval_id, p.tenant_id)
    except ApprovalError as e:
        raise HTTPException(e.status, e.message) from e
    if not AgentService.can_view_request(p, req):
        raise HTTPException(404, "approval request not found")
    eligibility = None
    if p.role in APPROVER_ROLES and p.sub != req["requester_id"] and req["status"] == "pending":
        eligibility = await svc.eligibility(p, token, req)
    return {**req, "eligibility": eligibility, "is_mine": p.sub == req["requester_id"]}


@router.post("/approvals/{approval_id}/decision")
async def decide(approval_id: str, body: DecisionIn, p: CurrentUser, token: Token, svc: Svc) -> dict[str, Any]:
    try:
        return await svc.decide(approval_id, p, token, body)
    except ApprovalError as e:
        raise HTTPException(e.status, e.message) from e


@router.post("/approvals/{approval_id}/resume")
async def resume(approval_id: str, p: CurrentUser, svc: Svc) -> dict[str, Any]:
    try:
        return await svc.resume(approval_id, p)
    except ApprovalError as e:
        raise HTTPException(e.status, e.message) from e
