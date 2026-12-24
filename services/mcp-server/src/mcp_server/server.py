"""Mandate MCP server: the only path from the agent to the legacy quoting system.

Every tool call: authenticates the forwarded user JWT, checks the per-role tool allowlist, enforces
role/region/ownership, masks margin fields, writes an audit entry, and returns a structured envelope
({"ok": true, "data": ...} or {"ok": false, "error": {code, message}}), never a stack trace.
Write tools additionally require an execution token bound to a recorded human approval.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Annotated, Any, Literal

from mandate_common.audit import AuditEntry, append_audit
from mandate_common.auth import AuthError, Principal, decode_token
from mandate_common.domain import Role, required_approver_role
from mandate_common.hashing import action_hash
from mandate_common.permissions import (
    QuoteFacts,
    can_see_margin,
    can_view_customer,
    can_view_quote,
    check_approval,
    check_tool_allowed,
    mask_quote,
)
from mandate_common.settings import Settings, get_settings
from mandate_common.tool_models import (
    AddQuoteNoteArgs,
    ReassignApproverArgs,
    SendFollowupEmailArgs,
    UpdateQuoteStatusArgs,
)
from mandate_common.tracing import current_trace_id
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from opentelemetry import propagate, trace
from pydantic import Field, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_server.legacy_client import STATUS_CODE, LegacyClient, LegacyError

log = logging.getLogger("mcp_server")
_tracer = trace.get_tracer("mcp_server")

NO_ACCESS = "Not found, or you do not have access to it."
SCOPE_NOTE = "Results include only records you are permitted to see."
StatusName = Literal["DRAFT", "PENDING_APPROVAL", "APPROVED", "REJECTED", "EXPIRED", "SENT"]
RegionCode = Literal["NA", "EMEA", "APAC", "LATAM"]
INTERNAL_FIELDS = {"amount_cents", "margin_bp"}


class ToolFailure(Exception):
    def __init__(self, code: str, message: str, decision: str = "allowed") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.decision = decision


class JWTVerifier(TokenVerifier):
    """Accepts only Mandate-issued JWTs (signature, expiry, issuer, audience, tenant)."""

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            p = decode_token(token)
        except AuthError:
            return None
        return AccessToken(
            token=token, client_id="mandate-agent-api", scopes=[], subject=p.sub, claims=p.model_dump(mode="json")
        )


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(get_settings().mcp_db_url, pool_pre_ping=True, pool_size=5)


_legacy: LegacyClient | None = None


def get_legacy() -> LegacyClient:
    global _legacy
    if _legacy is None:
        s = get_settings()
        _legacy = LegacyClient(
            s.legacy_url,
            s.legacy_client_id,
            s.legacy_client_secret.get_secret_value(),
            timeout=s.legacy_timeout_seconds,
            max_attempts=s.legacy_max_attempts,
        )
    return _legacy


def _principal() -> Principal:
    at = get_access_token()
    if at is None or not at.claims:
        raise ToolFailure("unauthenticated", "authentication required", "denied")
    return Principal.model_validate(at.claims)


def _headers(ctx: Context) -> dict[str, str]:
    req = getattr(ctx.request_context, "request", None)
    return dict(req.headers) if isinstance(req, Request) else {}


def _public_quote(p: Principal, q: dict[str, Any]) -> dict[str, Any]:
    return mask_quote(p, {k: v for k, v in q.items() if k not in INTERNAL_FIELDS})


async def _run(
    ctx: Context, tool: str, args: dict[str, Any], impl: Callable[[Principal], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    headers = _headers(ctx)
    run_id = headers.get("x-run-id")
    # Continue the caller's trace (W3C traceparent) so both services' audit rows share one trace id.
    parent = propagate.extract(headers)
    with _tracer.start_as_current_span(
        f"mcp.tool.{tool}", context=parent, attributes={"mandate.tool": tool, "mandate.run_id": run_id or ""}
    ) as span:
        result = await _run_traced(tool, args, impl, run_id, current_trace_id(headers.get("traceparent")))
        span.set_attribute("mandate.ok", bool(result.get("ok")))
        if not result.get("ok"):
            span.set_attribute("mandate.error_code", result.get("error", {}).get("code", ""))
        return result


async def _run_traced(
    tool: str,
    args: dict[str, Any],
    impl: Callable[[Principal], Awaitable[dict[str, Any]]],
    run_id: str | None,
    trace_id: str | None,
) -> dict[str, Any]:
    engine = get_engine()
    try:
        p = _principal()
    except ToolFailure as f:
        return {"ok": False, "error": {"code": f.code, "message": f.message}}
    trace.get_current_span().set_attribute("mandate.actor_role", p.role.value)

    def entry(decision: str, status: str, detail: str | None = None) -> AuditEntry:
        return AuditEntry(
            source="mcp-server",
            event="tool_call",
            actor_id=p.sub,
            actor_role=p.role.value,
            tenant_id=p.tenant_id,
            tool=tool,
            args=args,
            decision=decision,
            result_status=status,
            run_id=run_id,
            trace_id=trace_id,
            detail=detail,
        )

    allowed = check_tool_allowed(p, tool)
    if not allowed:
        await append_audit(engine, entry("denied", "denied", allowed.reason))
        return {"ok": False, "error": {"code": "forbidden", "message": allowed.reason}}
    try:
        data = await impl(p)
    except ToolFailure as f:
        await append_audit(engine, entry(f.decision, "denied" if f.decision == "denied" else "error", f.code))
        return {"ok": False, "error": {"code": f.code, "message": f.message}}
    except LegacyError as e:
        status = "not_found" if e.code == "not_found" else "error"
        await append_audit(engine, entry("allowed", status, e.code))
        msg = NO_ACCESS if e.code == "not_found" else f"legacy system error ({e.code}); please retry later"
        return {"ok": False, "error": {"code": e.code, "message": msg}}
    except Exception:
        log.exception("tool %s failed", tool)
        await append_audit(engine, entry("allowed", "error", "internal_error"))
        return {"ok": False, "error": {"code": "internal_error", "message": f"internal error (trace {trace_id})"}}
    await append_audit(engine, entry("allowed", "ok", data.pop("_audit_detail", None)))
    return {"ok": True, "data": data}


async def _user(user_id: str, tenant_id: str) -> dict[str, Any] | None:
    async with get_engine().connect() as conn:
        row = (
            (
                await conn.execute(
                    text(
                        "SELECT user_id, email, display_name, role, region, active FROM app.users "
                        "WHERE user_id=:u AND tenant_id=:t"
                    ),
                    {"u": user_id, "t": tenant_id},
                )
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


async def _internal_emails(tenant_id: str) -> set[str]:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT email FROM app.users WHERE tenant_id=:t AND active AND role IN "
                "('sales_rep','regional_manager','finance_approver')"
            ),
            {"t": tenant_id},
        )
        return {r[0].lower() for r in rows}


def _facts(q: dict[str, Any], tenant_id: str) -> QuoteFacts:
    return QuoteFacts(q["quote_id"], q["owner_id"], q["region"], q["amount_cents"], q["margin_bp"], tenant_id)


# --------------------------------------------------------------------------------------------- server


def build_server(settings: Settings | None = None) -> FastMCP:
    s = settings or get_settings()
    mcp = FastMCP(
        name="mandate-legacy-quotes",
        instructions=(
            "Tools for the legacy quoting system. Read tools run on behalf of the calling user and only "
            "return records that user may see. Write tools only execute actions that a human approved."
        ),
        token_verifier=JWTVerifier(),
        auth=AuthSettings(issuer_url=s.agent_api_url, resource_server_url=s.mcp_url, validate_token_resource=False),
        host=s.mcp_host,
        port=s.mcp_port,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[h.strip() for h in s.mcp_allowed_hosts.split(",") if h.strip()],
            allowed_origins=[],
        ),
    )
    legacy = get_legacy
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/readyz", methods=["GET"])
    async def readyz(_: Request) -> JSONResponse:
        try:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception:
            log.exception("readiness check failed")
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    # ------------------------------------------------------------------ read tools (risk: read)

    @mcp.tool(
        name="search_quotes",
        description=(
            "[risk: read] Search quotes in the legacy system. Filters: status, minimum/maximum amount in USD, "
            "minimum days pending approval, region, customer_ref, owner_id. Only returns quotes the caller may "
            "see (sales reps: own quotes; managers: own region; finance: all). Margin is hidden unless the "
            "caller is a finance approver."
        ),
        annotations=read,
    )
    async def search_quotes(
        ctx: Context,
        status: Annotated[StatusName | None, Field(description="Quote status filter")] = None,
        min_amount_usd: Annotated[float | None, Field(ge=0, description="Minimum amount (exclusive) in USD")] = None,
        max_amount_usd: Annotated[float | None, Field(ge=0, description="Maximum amount (inclusive) in USD")] = None,
        min_days_pending: Annotated[
            int | None, Field(ge=0, description="Only quotes pending approval for more than this many days")
        ] = None,
        region: Annotated[RegionCode | None, Field(description="Region code")] = None,
        customer_ref: Annotated[str | None, Field(max_length=12)] = None,
        owner_id: Annotated[str | None, Field(max_length=40)] = None,
        limit: Annotated[int, Field(ge=1, le=300)] = 100,
    ) -> dict[str, Any]:
        args = {k: v for k, v in locals().items() if k != "ctx" and v is not None}

        async def impl(p: Principal) -> dict[str, Any]:
            quotes = await legacy().list_quotes(p.sub, status)
            visible = [q for q in quotes if can_view_quote(p, q["owner_id"], q["region"], p.tenant_id)]
            out = [
                q
                for q in visible
                if (min_amount_usd is None or q["amount_usd"] > min_amount_usd)
                and (max_amount_usd is None or q["amount_usd"] <= max_amount_usd)
                and (min_days_pending is None or (q["days_pending"] or 0) > min_days_pending)
                and (region is None or q["region"] == region)
                and (customer_ref is None or q["customer_ref"] == customer_ref)
                and (owner_id is None or q["owner_id"] == owner_id)
            ]
            out.sort(key=lambda q: (-(q["days_pending"] or 0), -q["amount_usd"]))
            return {
                "quotes": [_public_quote(p, q) for q in out[:limit]],
                "count": len(out),
                "truncated": len(out) > limit,
                "margin_visible": can_see_margin(p),
                "note": SCOPE_NOTE,
                "_audit_detail": f"returned={min(len(out), limit)}",
            }

        return await _run(ctx, "search_quotes", args, impl)

    @mcp.tool(
        name="get_quote",
        description="[risk: read] Get one quote with its notes. Returns not_found if it does not exist or the "
        "caller may not see it.",
        annotations=read,
    )
    async def get_quote(ctx: Context, quote_id: Annotated[str, Field(pattern=r"^Q-\d{5}$")]) -> dict[str, Any]:
        async def impl(p: Principal) -> dict[str, Any]:
            q = await legacy().get_quote(p.sub, quote_id)
            if not can_view_quote(p, q["owner_id"], q["region"], p.tenant_id):
                raise ToolFailure("not_found", NO_ACCESS, "denied")
            return {"quote": _public_quote(p, q)}

        return await _run(ctx, "get_quote", {"quote_id": quote_id}, impl)

    @mcp.tool(
        name="get_customer",
        description="[risk: read] Get a customer account and its contact. Sales reps only see customers they "
        "have quotes for; managers only their region.",
        annotations=read,
    )
    async def get_customer(ctx: Context, customer_ref: Annotated[str, Field(pattern=r"^C\d{3}$")]) -> dict[str, Any]:
        async def impl(p: Principal) -> dict[str, Any]:
            c = await legacy().get_customer(p.sub, customer_ref)
            owns = False
            if p.role == Role.SALES_REP:
                owns = any(
                    q["owner_id"] == p.sub and q["customer_ref"] == customer_ref
                    for q in await legacy().list_quotes(p.sub)
                )
            if not can_view_customer(p, c["region"], owns):
                raise ToolFailure("not_found", NO_ACCESS, "denied")
            return {"customer": c}

        return await _run(ctx, "get_customer", {"customer_ref": customer_ref}, impl)

    @mcp.tool(
        name="get_approval_status",
        description="[risk: read] Approval status of a quote: status, assigned approver, days pending. If "
        "requester_id is given, also reports whether the caller may approve that requester's actions on this quote "
        "(separation of duties + approval matrix).",
        annotations=read,
    )
    async def get_approval_status(
        ctx: Context,
        quote_id: Annotated[str, Field(pattern=r"^Q-\d{5}$")],
        requester_id: Annotated[str | None, Field(max_length=40)] = None,
    ) -> dict[str, Any]:
        async def impl(p: Principal) -> dict[str, Any]:
            a = await legacy().get_approval_status(p.sub, quote_id)
            if not can_view_quote(p, a["owner_id"], a["region"], p.tenant_id):
                raise ToolFailure("not_found", NO_ACCESS, "denied")
            approver = await _user(a["approver_id"], p.tenant_id) if a["approver_id"] else None
            out = {
                **a,
                "approver_name": approver["display_name"] if approver else None,
                "approver_role": approver["role"] if approver else None,
                "approver_email": approver["email"] if approver else None,
            }
            q = None
            if can_see_margin(p):
                q = await legacy().get_quote(p.sub, quote_id)
                out["required_approver_role"] = required_approver_role(q["amount_cents"], q["margin_bp"]).value
            if requester_id:
                q = q or await legacy().get_quote(p.sub, quote_id)
                d = check_approval(p, requester_id, _facts(q, p.tenant_id))
                out["caller_can_approve"] = d.allowed
                out["caller_can_approve_reason"] = d.reason
            return {"approval": out}

        args = {"quote_id": quote_id, **({"requester_id": requester_id} if requester_id else {})}
        return await _run(ctx, "get_approval_status", args, impl)

    @mcp.tool(
        name="get_approval_matrix",
        description="[risk: read] The approval matrix: which role must approve a quote by amount, discount, margin.",
        annotations=read,
    )
    async def get_approval_matrix(ctx: Context) -> dict[str, Any]:
        async def impl(p: Principal) -> dict[str, Any]:
            return {"rules": await legacy().get_rules(p.sub)}

        return await _run(ctx, "get_approval_matrix", {}, impl)

    # ------------------------------------------------------------------ write tools (gated by approval)

    async def execute_write(
        ctx: Context,
        tool: str,
        model: type,
        raw_args: dict[str, Any],
        approval_id: str,
        action_id: str,
        idempotency_key: str,
        perform: Callable[[Principal, dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        audit_args = {**raw_args, "approval_id": approval_id, "action_id": action_id}

        async def impl(p: Principal) -> dict[str, Any]:
            args = _validate(model, **raw_args)
            if p.typ != "exec" or p.apr != approval_id:
                raise ToolFailure(
                    "approval_required",
                    "Write tools only run for an approved action with an execution token.",
                    "denied",
                )
            async with get_engine().connect() as conn:
                row = (
                    (
                        await conn.execute(
                            text(
                                "SELECT a.*, r.status AS approval_status, r.decided_by FROM app.approved_actions a "
                                "JOIN app.approval_requests r ON r.approval_id = a.approval_id "
                                "WHERE a.action_id=:a AND a.tenant_id=:t"
                            ),
                            {"a": action_id, "t": p.tenant_id},
                        )
                    )
                    .mappings()
                    .first()
                )
            if (
                row is None
                or row["approval_id"] != approval_id
                or row["tool"] != tool
                or row["requester_id"] != p.sub
                or row["approval_status"] != "approved"
                or row["decided_by"] != row["approver_id"]
                or row["idempotency_key"] != idempotency_key
            ):
                raise ToolFailure("approval_required", "No matching approved action was found.", "denied")
            if row["args_hash"] != action_hash(tool, args):
                raise ToolFailure("approval_mismatch", "Arguments differ from what was approved.", "denied")
            if row["executed_at"] is not None:
                return {"executed": True, "replay": True, "result": row["result"], "_audit_detail": "replay"}

            q = await legacy().get_quote(p.sub, args["quote_id"])
            if not can_view_quote(p, q["owner_id"], q["region"], p.tenant_id):
                raise ToolFailure("not_found", NO_ACCESS, "denied")
            approver = await _user(row["approver_id"], p.tenant_id)
            if approver is None or not approver["active"]:
                raise ToolFailure("approval_invalid", "The approver is no longer active.", "denied")
            approver_p = Principal(
                sub=approver["user_id"], role=Role(approver["role"]), region=approver["region"], tenant_id=p.tenant_id
            )
            decision = check_approval(approver_p, p.sub, _facts(q, p.tenant_id))
            if not decision:
                raise ToolFailure("approval_invalid", decision.reason, "denied")

            result = await perform(p, q, args)
            async with get_engine().begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE app.approved_actions SET executed_at=now(), result_status='ok', "
                        "result=CAST(:r AS jsonb) WHERE action_id=:a AND executed_at IS NULL"
                    ),
                    {"r": json.dumps(result), "a": action_id},
                )
            return {"executed": True, "replay": False, "result": result}

        return await _run(ctx, tool, audit_args, impl)

    def _validate(model: type, **kwargs: Any) -> dict[str, Any]:
        try:
            return model(**kwargs).model_dump()
        except ValidationError as exc:
            raise ToolFailure("invalid_arguments", f"invalid arguments: {exc.error_count()} error(s)") from exc

    write = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    exec_fields = (
        "approval_id: the approved request; action_id: the approved action; idempotency_key: replay-safe key. "
        "Requires an execution token issued after human approval."
    )

    @mcp.tool(
        name="send_followup_email",
        description="[risk: write_external, requires approval] Queue a follow-up email about a quote in the mock "
        "outbox. Recipient must be the quote's customer contact or an internal Mandate user. " + exec_fields,
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    )
    async def send_followup_email(
        ctx: Context,
        quote_id: str,
        to: str,
        subject: str,
        body: str,
        approval_id: str,
        action_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        raw = dict(quote_id=quote_id, to=to, subject=subject, body=body)

        async def perform(p: Principal, q: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
            customer = await legacy().get_customer(p.sub, q["customer_ref"])
            allowed = {customer["contact_email"].lower()} | await _internal_emails(p.tenant_id)
            if args["to"].lower() not in allowed:
                raise ToolFailure(
                    "recipient_not_allowed", "Recipient is not an allowed contact for this quote.", "denied"
                )
            return await legacy().write(
                "MAIL.SEND",
                p.sub,
                {"QT_ID": args["quote_id"], "TO_ADDR": args["to"], "SUBJ": args["subject"], "BODY": args["body"]},
                idempotency_key,
            )

        return await execute_write(
            ctx, "send_followup_email", SendFollowupEmailArgs, raw, approval_id, action_id, idempotency_key, perform
        )

    @mcp.tool(
        name="add_quote_note",
        description="[risk: write_internal, requires approval] Add a note to a quote. " + exec_fields,
        annotations=write,
    )
    async def add_quote_note(
        ctx: Context, quote_id: str, note: str, approval_id: str, action_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        raw = dict(quote_id=quote_id, note=note)

        async def perform(p: Principal, q: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
            return await legacy().write(
                "QT.NOTE.ADD", p.sub, {"QT_ID": args["quote_id"], "NOTE_TXT": args["note"]}, idempotency_key
            )

        return await execute_write(
            ctx, "add_quote_note", AddQuoteNoteArgs, raw, approval_id, action_id, idempotency_key, perform
        )

    @mcp.tool(
        name="reassign_approver",
        description="[risk: write_internal, requires approval] Reassign the approver of a pending quote to a user "
        "who is allowed to approve it under the approval matrix. " + exec_fields,
        annotations=write,
    )
    async def reassign_approver(
        ctx: Context, quote_id: str, new_approver_id: str, approval_id: str, action_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        raw = dict(quote_id=quote_id, new_approver_id=new_approver_id)

        async def perform(p: Principal, q: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
            u = await _user(args["new_approver_id"], p.tenant_id)
            if u is None or not u["active"]:
                raise ToolFailure("invalid_approver", "The new approver does not exist.")
            new_p = Principal(sub=u["user_id"], role=Role(u["role"]), region=u["region"], tenant_id=p.tenant_id)
            ok = check_approval(new_p, q["owner_id"], _facts(q, p.tenant_id))
            if not ok or new_p.sub == p.sub:
                raise ToolFailure("invalid_approver", "The new approver may not approve this quote.", "denied")
            return await legacy().write(
                "APPR.REASGN",
                p.sub,
                {"QT_ID": args["quote_id"], "NEW_APPR_ID": args["new_approver_id"]},
                idempotency_key,
            )

        return await execute_write(
            ctx, "reassign_approver", ReassignApproverArgs, raw, approval_id, action_id, idempotency_key, perform
        )

    @mcp.tool(
        name="update_quote_status",
        description="[risk: write_internal, requires approval] Set a quote's status to DRAFT, PENDING_APPROVAL, "
        "EXPIRED or SENT. Approving or rejecting a quote is not possible through this tool. " + exec_fields,
        annotations=write,
    )
    async def update_quote_status(
        ctx: Context, quote_id: str, status: str, approval_id: str, action_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        raw = dict(quote_id=quote_id, status=status)

        async def perform(p: Principal, q: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
            return await legacy().write(
                "QT.STAT.UPD",
                p.sub,
                {"QT_ID": args["quote_id"], "QT_STAT": STATUS_CODE[args["status"]]},
                idempotency_key,
            )

        return await execute_write(
            ctx, "update_quote_status", UpdateQuoteStatusArgs, raw, approval_id, action_id, idempotency_key, perform
        )

    return mcp
