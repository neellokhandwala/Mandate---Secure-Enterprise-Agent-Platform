"""ToolGateway: the only way the agent calls tools during planning/gathering.

Enforced in code, whatever the model asks for: per-role allowlist, write tools are never callable here
(they only run after a recorded approval), a per-run tool-call cap, and audit of every decision.
"""

from __future__ import annotations

import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from mandate_common.audit import AuditEntry, append_audit
from mandate_common.auth import Principal
from mandate_common.permissions import WRITE_TOOLS, check_tool_allowed
from mandate_common.tracing import current_trace_id
from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncEngine

from agent_api.agent import context as runctx
from agent_api.mcp_client import MCPCaller, mcp_session
from agent_api.rag.retrieve import search_documents

_tracer = trace.get_tracer("agent_api.gateway")

READ_ARG_FIELDS: dict[str, tuple[str, ...]] = {
    "search_quotes": (
        "status",
        "min_amount_usd",
        "max_amount_usd",
        "min_days_pending",
        "region",
        "customer_ref",
        "owner_id",
        "limit",
    ),
    "get_quote": ("quote_id",),
    "get_customer": ("customer_ref",),
    "get_approval_status": ("quote_id", "requester_id"),
    "get_approval_matrix": (),
    "search_documents": ("query", "quote_ids", "k"),
}


@dataclass
class ToolGateway:
    principal: Principal
    run_id: str
    engine: AsyncEngine
    mcp_url: str
    cap: int
    used: int = 0
    log: list[dict[str, Any]] = field(default_factory=list)
    _stack: AsyncExitStack | None = None
    _mcp: MCPCaller | None = None

    async def __aenter__(self) -> ToolGateway:
        self._stack = AsyncExitStack()
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._stack:
            await self._stack.aclose()

    async def _deny(self, tool: str, args: dict[str, Any], reason: str) -> dict[str, Any]:
        await append_audit(
            self.engine,
            AuditEntry(
                source="agent-api",
                event="tool_call",
                actor_id=self.principal.sub,
                actor_role=self.principal.role.value,
                tenant_id=self.principal.tenant_id,
                tool=tool,
                args=args,
                decision="denied",
                result_status="denied",
                run_id=self.run_id,
                trace_id=current_trace_id(),
                detail=reason,
            ),
        )
        record = {"tool": tool, "args": args, "decision": "denied", "status": "denied", "reason": reason}
        self.log.append(record)
        await runctx.emit(self.engine, self.run_id, "tool", tool, {"decision": "denied", "reason": reason})
        return {"ok": False, "error": {"code": "denied", "message": reason}}

    async def _mcp_caller(self) -> MCPCaller:
        if self._mcp is None:
            ctx = runctx.get(self.run_id)
            token = ctx.access_token if ctx else None
            if not token or self._stack is None:
                raise RuntimeError("no user token available for this run")
            # Identity propagation: the MCP server sees the end user's own token, never a service account.
            self._mcp = await self._stack.enter_async_context(mcp_session(self.mcp_url, token, run_id=self.run_id))
        return self._mcp

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        with _tracer.start_as_current_span(
            f"tool.{tool}", attributes={"mandate.run_id": self.run_id, "mandate.tool": tool}
        ) as span:
            result = await self._call(tool, args)
            span.set_attribute("mandate.ok", bool(result.get("ok")))
            return result

    async def _call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool in WRITE_TOOLS:
            return await self._deny(tool, args, "write tools cannot be called directly; they require human approval")
        allowed = check_tool_allowed(self.principal, tool)
        if not allowed:
            return await self._deny(tool, args, allowed.reason)
        if self.used >= self.cap:
            return await self._deny(tool, args, f"tool call limit of {self.cap} per run reached")
        self.used += 1
        clean = {k: v for k, v in args.items() if k in READ_ARG_FIELDS[tool] and v is not None}
        t0 = time.perf_counter()
        if tool == "search_documents":
            hits = await search_documents(
                self.engine,
                self.principal,
                str(clean.get("query", "")),
                k=int(clean.get("k", 6)),
                quote_ids=clean.get("quote_ids"),
            )
            result: dict[str, Any] = {"ok": True, "data": {"hits": [h.__dict__ for h in hits]}}
            await append_audit(
                self.engine,
                AuditEntry(
                    source="agent-api",
                    event="tool_call",
                    actor_id=self.principal.sub,
                    actor_role=self.principal.role.value,
                    tenant_id=self.principal.tenant_id,
                    tool=tool,
                    args=clean,
                    decision="allowed",
                    result_status="ok",
                    run_id=self.run_id,
                    trace_id=current_trace_id(),
                    detail=f"hits={len(hits)} docs={','.join(h.doc_id for h in hits)}"[:900],
                ),
            )
        else:
            result = await (await self._mcp_caller()).call(tool, clean)
        latency = int((time.perf_counter() - t0) * 1000)
        status = "ok" if result.get("ok") else result.get("error", {}).get("code", "error")
        self.log.append({"tool": tool, "args": clean, "decision": "allowed", "status": status, "latency_ms": latency})
        await runctx.emit(
            self.engine, self.run_id, "tool", tool, {"decision": "allowed", "status": status, "args": clean}, latency
        )
        return result
