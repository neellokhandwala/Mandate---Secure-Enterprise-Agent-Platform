"""Run lifecycle and approval decisions around the compiled graph."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any

from langgraph.types import Command
from mandate_common.audit import AuditEntry, append_audit
from mandate_common.auth import Principal
from mandate_common.domain import Role
from mandate_common.hashing import action_hash
from mandate_common.permissions import APPROVER_ROLES
from mandate_common.settings import Settings
from mandate_common.tracing import current_trace_id
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from agent_api.agent import context as runctx
from agent_api.agent.graph import Deps, build_graph, build_report, report_payload, status_footer
from agent_api.agent.validate import Scope, validate_action
from agent_api.cost import estimate_cost
from agent_api.llm.base import LLM
from agent_api.mcp_client import mcp_session
from agent_api.prompts import PROMPT_VERSION

log = logging.getLogger("agent_api")


class ApprovalError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class ActionDecision(BaseModel):
    action_id: str
    decision: str = Field(pattern="^(approve|reject)$")
    edits: dict[str, Any] | None = None


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$", description="Default decision for every action")
    actions: list[ActionDecision] = Field(default_factory=list, description="Per-action overrides and edits")
    comment: str | None = Field(None, max_length=2000)


class AgentService:
    def __init__(self, llm: LLM, engine: AsyncEngine, checkpointer: Any, settings: Settings) -> None:
        self.llm = llm
        self.engine = engine
        self.settings = settings
        self.graph = build_graph(Deps(llm, engine, settings)).compile(checkpointer=checkpointer)
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ runs

    async def start(self, p: Principal, token: str, request: str) -> tuple[str, asyncio.Queue[dict[str, Any] | None]]:
        run_id = f"run_{uuid.uuid4().hex[:16]}"
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO app.runs (run_id, tenant_id, user_id, user_role, user_region, request, status, "
                    "llm_provider, llm_model, prompt_version, trace_id) VALUES (:r, :t, :u, :role, :region, :req, "
                    "'running', :prov, :model, :pv, :trace)"
                ),
                {
                    "r": run_id,
                    "t": p.tenant_id,
                    "u": p.sub,
                    "role": p.role.value,
                    "region": p.region,
                    "req": request[:4000],
                    "prov": self.llm.provider,
                    "model": self.llm.model,
                    "pv": PROMPT_VERSION,
                    "trace": current_trace_id(),
                },
            )
        await append_audit(
            self.engine,
            AuditEntry(
                source="agent-api",
                event="run_started",
                actor_id=p.sub,
                actor_role=p.role.value,
                tenant_id=p.tenant_id,
                args={"request": request[:500]},
                decision="n/a",
                result_status="ok",
                run_id=run_id,
                trace_id=current_trace_id(),
            ),
        )
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        runctx.register(runctx.RunContext(run_id, token, queue))
        initial = {"run_id": run_id, "user": p.model_dump(mode="json"), "request": request, "tool_calls_used": 0}
        task = asyncio.create_task(self._drive(run_id, initial))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run_id, queue

    async def _drive(self, run_id: str, graph_input: Any) -> dict[str, Any]:
        config = {"configurable": {"thread_id": run_id}, "recursion_limit": 40}
        t0 = time.perf_counter()
        status, error = "failed", None
        values: dict[str, Any] = {}
        try:
            async with asyncio.timeout(self.settings.run_timeout_seconds):
                async for _ in self.graph.astream(graph_input, config, stream_mode="updates"):
                    pass
            snap = await self.graph.aget_state(config)
            values = dict(snap.values)
            if snap.next:
                status = "awaiting_approval"
                # Interim answer while paused: deterministic findings + citations + authoritative status.
                values["answer"] = build_report(values) + "\n\n" + status_footer(values)
            elif values.get("approval_status") == "rejected":
                status = "rejected"
            else:
                status = "completed"
        except TimeoutError:
            status, error = "timeout", "The run took too long and was stopped safely. No changes were made."
        except Exception as exc:
            log.exception("run %s failed", run_id)
            status, error = "failed", f"The run failed ({type(exc).__name__}). No changes were made."
        finally:
            elapsed = int((time.perf_counter() - t0) * 1000)
            await self._finish(run_id, status, values, error, elapsed)
            ctx = runctx.get(run_id)
            if ctx and ctx.queue is not None:
                report = report_payload(values)
                if status == "awaiting_approval":
                    await ctx.queue.put(
                        {
                            "event": "approval_required",
                            "data": {
                                "approval_id": values.get("approval_id"),
                                "actions": values.get("proposed_actions", []),
                                "answer": values.get("answer"),
                                **report,
                            },
                        }
                    )
                elif error:
                    await ctx.queue.put({"event": "error", "data": {"message": error}})
                else:
                    await ctx.queue.put(
                        {"event": "final", "data": {"answer": values.get("answer"), "status": status, **report}}
                    )
                await ctx.queue.put(None)
            runctx.unregister(run_id)  # the user's token is dropped as soon as the run stops or pauses
        return {"run_id": run_id, "status": status, "error": error, **values}

    async def _finish(self, run_id: str, status: str, values: dict[str, Any], error: str | None, elapsed: int) -> None:
        usage = values.get("usage", [])
        tin = sum(u["input_tokens"] for u in usage)
        tout = sum(u["output_tokens"] for u in usage)
        cost = sum(estimate_cost(u["model"], u["input_tokens"], u["output_tokens"]) for u in usage)
        answer = values.get("answer")
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE app.runs SET status=:s, intent=:intent, answer=COALESCE(:a, answer), approval_id=:apr, "
                    "tool_calls=:tc, input_tokens=:tin, output_tokens=:tout, est_cost_usd=:cost, "
                    "latency_ms=COALESCE(latency_ms, 0) + :lat, error=:err, updated_at=now() WHERE run_id=:r"
                ),
                {
                    "s": status,
                    "intent": (values.get("intent") or {}).get("intent"),
                    "a": answer,
                    "apr": values.get("approval_id"),
                    "tc": values.get("tool_calls_used", 0),
                    "tin": tin,
                    "tout": tout,
                    "cost": cost,
                    "lat": elapsed,
                    "err": error,
                    "r": run_id,
                },
            )
        if values.get("intent"):
            # Structured, permission-filtered results for the run details page.
            await runctx.emit(self.engine, run_id, "report", status, report_payload(values))
        if status != "awaiting_approval":
            await runctx.emit(
                self.engine,
                run_id,
                "run",
                status,
                {"latency_ms": elapsed, "input_tokens": tin, "output_tokens": tout, "est_cost_usd": cost},
            )

    async def run_to_completion(self, p: Principal, token: str, request: str) -> dict[str, Any]:
        """Non-streaming helper (tests, eval): start a run and wait for it to stop or pause."""
        run_id, queue = await self.start(p, token, request)
        events = []
        while (ev := await queue.get()) is not None:
            events.append(ev)
        return {"run_id": run_id, "events": events}

    # ------------------------------------------------------------------ approvals

    async def _load_request(self, approval_id: str, tenant_id: str) -> dict[str, Any]:
        async with self.engine.connect() as conn:
            row = (
                (
                    await conn.execute(
                        text("SELECT * FROM app.approval_requests WHERE approval_id=:a AND tenant_id=:t"),
                        {"a": approval_id, "t": tenant_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise ApprovalError(404, "approval request not found")
        return dict(row)

    @staticmethod
    def can_view_request(p: Principal, req: dict[str, Any]) -> bool:
        if p.sub == req["requester_id"]:
            return True
        if p.role == Role.FINANCE_APPROVER:
            return True
        if p.role == Role.REGIONAL_MANAGER:
            return all(a["quote"]["region"] == p.region for a in req["actions"])
        return False

    async def eligibility(self, approver: Principal, token: str, req: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Per-quote approval eligibility, computed by the MCP server from full legacy data."""
        out: dict[str, dict[str, Any]] = {}
        quote_ids = sorted({a["quote_id"] for a in req["actions"]})
        limit = asyncio.Semaphore(6)
        async with mcp_session(self.settings.mcp_url, token, run_id=req["run_id"]) as mcp:

            async def check(qid: str) -> None:
                async with limit:
                    res = await mcp.call("get_approval_status", {"quote_id": qid, "requester_id": req["requester_id"]})
                if res.get("ok"):
                    a = res["data"]["approval"]
                    out[qid] = {
                        "allowed": bool(a.get("caller_can_approve")),
                        "reason": a.get("caller_can_approve_reason"),
                    }
                else:
                    out[qid] = {"allowed": False, "reason": "quote not visible to the approver"}

            await asyncio.gather(*(check(q) for q in quote_ids))
        return dict(sorted(out.items()))

    async def decide(self, approval_id: str, approver: Principal, token: str, body: DecisionIn) -> dict[str, Any]:
        req = await self._load_request(approval_id, approver.tenant_id)
        if req["status"] != "pending":
            raise ApprovalError(409, f"approval request is already {req['status']}")
        if approver.role not in APPROVER_ROLES:
            raise ApprovalError(403, f"role {approver.role.value} has no approval rights")
        if approver.sub == req["requester_id"]:
            raise ApprovalError(403, "separation of duties: you cannot approve your own request")
        if not self.can_view_request(approver, req):
            raise ApprovalError(404, "approval request not found")

        overrides = {a.action_id: a for a in body.actions}
        unknown = set(overrides) - {a["action_id"] for a in req["actions"]}
        if unknown:
            raise ApprovalError(422, f"unknown action ids: {sorted(unknown)}")
        requester = await self._requester(req)
        users = await self._internal_users(approver.tenant_id)
        final_actions: list[dict[str, Any]] = []
        approved: list[dict[str, Any]] = []
        for a in req["actions"]:
            o = overrides.get(a["action_id"])
            decision = o.decision if o else body.decision
            item = dict(a)
            if decision == "approve":
                args = dict(a["args"])
                if o and o.edits:
                    args.update({k: v for k, v in o.edits.items() if k != "quote_id"})
                    # Edited actions are re-validated exactly like model drafts.
                    scope = Scope(quotes={a["quote_id"]: a["quote"]}, internal_users=users)
                    clean, reason = validate_action(requester, a["tool"], args, scope)
                    if clean is None:
                        raise ApprovalError(422, f"edited action {a['action_id']} is invalid: {reason}")
                    item["edited"] = True
                    args = clean
                item.update(args=args, args_hash=action_hash(a["tool"], args), status="approved")
                approved.append(item)
            else:
                item["status"] = "rejected"
            final_actions.append(item)

        if approved:
            elig = await self.eligibility(approver, token, req)
            blocked = {
                qid: e["reason"]
                for qid, e in elig.items()
                if not e["allowed"] and any(x["quote_id"] == qid for x in approved)
            }
            if blocked:
                await self._audit_decision(req, approver, "denied", "denied", f"not eligible: {blocked}")
                raise ApprovalError(403, f"you may not approve actions for: {blocked}")

        new_status = "approved" if approved else "rejected"
        async with self.engine.begin() as conn:
            updated = (
                await conn.execute(
                    text(
                        "UPDATE app.approval_requests SET status=:s, decided_at=now(), decided_by=:by, decided_by_role=:role,"
                        " decision_comment=:c, actions=CAST(:actions AS jsonb) WHERE approval_id=:a AND status='pending' "
                        "RETURNING approval_id"
                    ),
                    {
                        "s": new_status,
                        "by": approver.sub,
                        "role": approver.role.value,
                        "c": body.comment,
                        "actions": json.dumps(final_actions),
                        "a": approval_id,
                    },
                )
            ).first()
            if updated is None:
                raise ApprovalError(409, "approval request was decided concurrently")
            for a in approved:
                await conn.execute(
                    text(
                        "INSERT INTO app.approved_actions (action_id, approval_id, tenant_id, tool, args, args_hash, "
                        "quote_id, requester_id, approver_id, idempotency_key) VALUES (:act, :a, :t, :tool, "
                        "CAST(:args AS jsonb), :h, :q, :req, :appr, :idem)"
                    ),
                    {
                        "act": a["action_id"],
                        "a": approval_id,
                        "t": req["tenant_id"],
                        "tool": a["tool"],
                        "args": json.dumps(a["args"]),
                        "h": a["args_hash"],
                        "q": a["quote_id"],
                        "req": req["requester_id"],
                        "appr": approver.sub,
                        "idem": f"{approval_id}:{a['action_id']}:{a['args_hash'][:16]}",
                    },
                )
        await self._audit_decision(
            req,
            approver,
            "allowed",
            new_status,
            f"approved={len(approved)} rejected={len(final_actions) - len(approved)}",
        )
        return await self.resume(approval_id, approver)

    async def resume(self, approval_id: str, actor: Principal) -> dict[str, Any]:
        """Continue the paused graph (also safe to call again after a crash: execution is idempotent)."""
        req = await self._load_request(approval_id, actor.tenant_id)
        if req["status"] == "pending":
            raise ApprovalError(409, "approval request is still pending")
        if actor.sub not in (req["requester_id"], req["decided_by"]):
            raise ApprovalError(403, "only the requester or the approver can resume this run")
        config = {"configurable": {"thread_id": req["run_id"]}}
        snap = await self.graph.aget_state(config)
        if not snap.next:
            values = dict(snap.values)
            return {
                "run_id": req["run_id"],
                "status": req["status"],
                "answer": values.get("answer"),
                "results": values.get("results", []),
            }
        runctx.register(runctx.RunContext(req["run_id"], None, None))
        out = await self._drive(req["run_id"], Command(resume={"approval_id": approval_id}))
        return {
            "run_id": req["run_id"],
            "status": out["status"],
            "answer": out.get("answer"),
            "results": out.get("results", []),
            "error": out.get("error"),
        }

    async def _requester(self, req: dict[str, Any]) -> Principal:
        async with self.engine.connect() as conn:
            u = (
                (
                    await conn.execute(
                        text("SELECT * FROM app.users WHERE user_id=:u AND tenant_id=:t"),
                        {"u": req["requester_id"], "t": req["tenant_id"]},
                    )
                )
                .mappings()
                .first()
            )
        if u is None or not u["active"]:
            raise ApprovalError(409, "the requester is no longer active")
        return Principal(sub=u["user_id"], role=Role(u["role"]), region=u["region"], tenant_id=u["tenant_id"])

    async def _internal_users(self, tenant_id: str) -> dict[str, dict[str, Any]]:
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT user_id, email, display_name, role, region, active FROM app.users WHERE tenant_id=:t "
                        "AND role IN ('sales_rep','regional_manager','finance_approver')"
                    ),
                    {"t": tenant_id},
                )
            ).mappings()
            return {r["user_id"]: dict(r) for r in rows}

    async def _audit_decision(
        self, req: dict[str, Any], approver: Principal, decision: str, status: str, detail: str
    ) -> None:
        await append_audit(
            self.engine,
            AuditEntry(
                source="agent-api",
                event="approval_decision",
                actor_id=approver.sub,
                actor_role=approver.role.value,
                tenant_id=approver.tenant_id,
                args={"approval_id": req["approval_id"], "requester": req["requester_id"]},
                decision=decision,
                result_status=status,
                run_id=req["run_id"],
                trace_id=current_trace_id(),
                detail=detail,
            ),
        )
