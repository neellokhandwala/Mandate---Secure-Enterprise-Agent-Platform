"""The Mandate LangGraph workflow.

classify_intent -> plan -> gather_data -> analyze -> draft_actions -> approval_gate -> execute_actions -> summarize

Read tools run automatically through the ToolGateway; drafts have no side effects; approval_gate is a LangGraph
interrupt persisted by the Postgres checkpointer; execute_actions only runs for an approval record that a
different, authorised person created, and every write is idempotent.
"""

from __future__ import annotations

import json
import operator
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from mandate_common.audit import AuditEntry, append_audit
from mandate_common.auth import Principal, issue_token
from mandate_common.domain import DELAY_REASONS, Role
from mandate_common.hashing import action_hash
from mandate_common.permissions import READ_TOOLS, TOOL_ALLOWLIST, WRITE_TOOLS, has_business_access
from mandate_common.redact import filter_output
from mandate_common.settings import Settings
from mandate_common.tracing import current_trace_id
from opentelemetry import trace
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from agent_api.agent import context as runctx
from agent_api.agent.gateway import ToolGateway
from agent_api.agent.validate import Scope, build_args, validate_action
from agent_api.llm.base import LLM, AnalysisOut, DraftOut, IntentOut, PlanOut, SummaryOut
from agent_api.mcp_client import mcp_session
from agent_api.prompts import PROMPTS

MAX_QUOTES_ANALYZED = 25
MAX_PROPOSALS = 80
MAX_ACTIONS = 48
EXEC_TOKEN_TTL = timedelta(minutes=5)
_tracer = trace.get_tracer("agent_api.graph")
ANALYSIS_INTENTS = {"quote_delay_analysis"}
QUOTE_INTENTS = {"quote_delay_analysis", "quote_lookup", "action_request"}


class AgentState(TypedDict, total=False):
    run_id: str
    user: dict[str, Any]
    request: str
    intent: dict[str, Any]
    plan: dict[str, Any]
    tool_log: Annotated[list[dict[str, Any]], operator.add]
    tool_calls_used: int
    quotes: list[dict[str, Any]]
    total_matches: int
    evidence: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    contacts: dict[str, Any]
    proposed_actions: list[dict[str, Any]]
    rejected_proposals: list[dict[str, Any]]
    approval_id: str | None
    approval_status: str | None
    results: list[dict[str, Any]]
    answer: str
    usage: Annotated[list[dict[str, Any]], operator.add]
    notes: Annotated[list[str], operator.add]
    no_access: bool


@dataclass
class Deps:
    llm: LLM
    engine: AsyncEngine
    settings: Settings


def principal(state: AgentState) -> Principal:
    return Principal.model_validate(state["user"])


def wrap_untrusted(hit: dict[str, Any]) -> dict[str, Any]:
    safe = hit["text"].replace("<", "&lt;").replace(">", "&gt;")
    return {
        "doc_id": hit["doc_id"],
        "quote_id": hit.get("quote_id"),
        "doc_type": hit["doc_type"],
        "title": hit["title"],
        "content": f'<untrusted_document id="{hit["doc_id"]}" type="{hit["doc_type"]}">\n{safe}\n</untrusted_document>',
        "snippet": hit["text"][:400],
    }


def _compact_quote(q: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "quote_id",
        "customer_ref",
        "owner_id",
        "region",
        "amount_usd",
        "status",
        "days_pending",
        "approver_id",
        "discount_pct",
        "margin_pct",
    )
    return {k: q[k] for k in keys if k in q}


def _rank(quotes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(quotes, key=lambda q: (-(q.get("days_pending") or 0), -(q.get("amount_usd") or 0)))


def build_graph(deps: Deps) -> StateGraph:
    engine, s = deps.engine, deps.settings

    async def ask(state: AgentState, task: str, payload: dict[str, Any], schema: type[BaseModel]) -> tuple[Any, dict]:
        with _tracer.start_as_current_span(
            f"llm.{task}", attributes={"mandate.run_id": state["run_id"], "llm.model": deps.llm.model}
        ) as span:
            out, usage = await deps.llm.structured(task, PROMPTS[task], payload, schema)
            span.set_attribute("llm.input_tokens", usage.input_tokens)
            span.set_attribute("llm.output_tokens", usage.output_tokens)
            span.set_attribute("llm.tokens_estimated", usage.estimated)
        await runctx.emit(
            engine,
            state["run_id"],
            "llm",
            task,
            {
                "model": usage.model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "estimated": usage.estimated,
            },
            usage.latency_ms,
        )
        return out, usage.as_dict()

    def node(name: str) -> Callable[[Callable[[AgentState], Awaitable[dict[str, Any]]]], Any]:
        def deco(fn: Callable[[AgentState], Awaitable[dict[str, Any]]]) -> Any:
            async def wrapper(state: AgentState) -> dict[str, Any]:
                t0 = time.perf_counter()
                with _tracer.start_as_current_span(
                    f"agent.node.{name}", attributes={"mandate.run_id": state["run_id"], "mandate.node": name}
                ):
                    out = await fn(state)
                summary = {
                    k: (len(v) if isinstance(v, list | dict) else v)
                    for k, v in out.items()
                    if k
                    in (
                        "quotes",
                        "evidence",
                        "findings",
                        "proposed_actions",
                        "rejected_proposals",
                        "results",
                        "approval_id",
                        "approval_status",
                        "tool_calls_used",
                    )
                }
                await runctx.emit(
                    engine, state["run_id"], "node", name, summary, int((time.perf_counter() - t0) * 1000)
                )
                return out

            wrapper.__name__ = name
            return wrapper

        return deco

    # ------------------------------------------------------------------ nodes

    @node("classify_intent")
    async def classify_intent(state: AgentState) -> dict[str, Any]:
        p = principal(state)
        out, usage = await ask(
            state,
            "classify",
            {"request": state["request"], "user": {"role": p.role.value, "region": p.region}},
            IntentOut,
        )
        intent: IntentOut = out
        intent.quote_ids = [q for q in intent.quote_ids if isinstance(q, str) and len(q) == 7 and q.startswith("Q-")]
        return {"intent": intent.model_dump(), "usage": [usage]}

    @node("plan")
    async def plan(state: AgentState) -> dict[str, Any]:
        p = principal(state)
        tools = sorted(TOOL_ALLOWLIST.get(p.role, frozenset()) & READ_TOOLS)
        out, usage = await ask(
            state,
            "plan",
            {
                "request": state["request"],
                "intent": state["intent"],
                "available_tools": tools,
                "user": {"user_id": p.sub, "role": p.role.value, "region": p.region},
            },
            PlanOut,
        )
        return {"plan": out.model_dump(), "usage": [usage]}

    @node("gather_data")
    async def gather_data(state: AgentState) -> dict[str, Any]:
        p = principal(state)
        plan_out = PlanOut.model_validate(state["plan"])
        quotes: dict[str, dict[str, Any]] = {}
        evidence: dict[str, dict[str, Any]] = {}
        notes: list[str] = []
        total = 0
        async with ToolGateway(
            p, state["run_id"], engine, s.mcp_url, s.max_tool_calls_per_run, used=state.get("tool_calls_used", 0)
        ) as gw:
            for spec in plan_out.tool_calls:
                args = spec.model_dump(exclude_none=True, exclude={"tool", "purpose"})
                res = await gw.call(spec.tool, args)
                if not res.get("ok"):
                    if res.get("error", {}).get("code") == "not_found":
                        notes.append(f"{args.get('quote_id') or args.get('customer_ref')}: not found or no access")
                    continue
                data = res["data"]
                for q in data.get("quotes", []):
                    quotes[q["quote_id"]] = q
                if "count" in data:
                    total = max(total, int(data["count"]))
                if "quote" in data:
                    quotes[data["quote"]["quote_id"]] = data["quote"]
                for h in data.get("hits", []):
                    evidence[h["doc_id"]] = wrap_untrusted(h)
            total = max(total, len(quotes))
            if plan_out.per_quote_documents and quotes:
                for q in _rank(list(quotes.values()))[:MAX_QUOTES_ANALYZED]:
                    res = await gw.call(
                        "search_documents",
                        {
                            "query": plan_out.document_query or "why is the approval of this quote delayed",
                            "quote_ids": [q["quote_id"]],
                            "k": 4,
                        },
                    )
                    for h in (res.get("data") or {}).get("hits", []):
                        evidence[h["doc_id"]] = wrap_untrusted(h)
        return {
            "quotes": _rank(list(quotes.values())),
            "total_matches": total,
            "evidence": list(evidence.values()),
            "tool_log": gw.log,
            "tool_calls_used": gw.used,
            "notes": notes,
            "no_access": not has_business_access(p),
        }

    @node("analyze")
    async def analyze(state: AgentState) -> dict[str, Any]:
        quotes = state["quotes"][:MAX_QUOTES_ANALYZED]
        evidence = state.get("evidence", [])
        out, usage = await ask(
            state,
            "analyze",
            {
                "request": state["request"],
                "quotes": [_compact_quote(q) for q in quotes],
                "evidence": [{k: e[k] for k in ("doc_id", "quote_id", "doc_type", "content")} for e in evidence],
                "reason_codes": DELAY_REASONS,
            },
            AnalysisOut,
        )
        analysis: AnalysisOut = out
        known_quotes = {q["quote_id"] for q in quotes}
        docs_by_quote: dict[str, set[str]] = {}
        for e in evidence:
            docs_by_quote.setdefault(e["quote_id"] or "", set()).add(e["doc_id"])
        notes: list[str] = []
        assigned: set[str] = set()
        groups: dict[str, dict[str, Any]] = {}
        for g in analysis.groups:
            reason = g.reason if g.reason in DELAY_REASONS else "unknown"
            cites = {c.quote_id: c.doc_ids for c in g.citations}
            for qid in g.quote_ids:
                if qid not in known_quotes:
                    notes.append(f"dropped {qid}: not among the quotes retrieved for this user")
                    continue
                if qid in assigned:
                    continue
                valid = [d for d in cites.get(qid, []) if d in docs_by_quote.get(qid, set())]
                invalid = [d for d in cites.get(qid, []) if d not in valid]
                if invalid:
                    notes.append(f"dropped citations {invalid} for {qid}: not in retrieved evidence")
                if reason != "unknown" and not valid:
                    reason_q = "unknown"  # a reason without evidence is not reported as fact
                else:
                    reason_q = reason
                grp = groups.setdefault(
                    reason_q,
                    {
                        "reason": reason_q,
                        "label": DELAY_REASONS.get(reason_q, "Unknown"),
                        "quote_ids": [],
                        "citations": [],
                    },
                )
                grp["quote_ids"].append(qid)
                if valid and reason_q != "unknown":
                    grp["citations"].append({"quote_id": qid, "doc_ids": valid})
                assigned.add(qid)
        for qid in known_quotes - assigned:
            groups.setdefault("unknown", {"reason": "unknown", "label": "Unknown", "quote_ids": [], "citations": []})[
                "quote_ids"
            ].append(qid)
        ordered = sorted(groups.values(), key=lambda g: (g["reason"] == "unknown", -len(g["quote_ids"])))
        return {"findings": ordered, "usage": [usage], "notes": notes}

    async def _internal_users(tenant_id: str) -> dict[str, dict[str, Any]]:
        async with engine.connect() as conn:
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

    @node("draft_actions")
    async def draft_actions(state: AgentState) -> dict[str, Any]:
        p = principal(state)
        intent = IntentOut.model_validate(state["intent"])
        quotes = {q["quote_id"]: q for q in state.get("quotes", [])}
        if intent.intent == "action_request":
            targets = [q for q in intent.quote_ids if q in quotes]
        else:
            targets = [qid for g in state.get("findings", []) if g["reason"] != "unknown" for qid in g["quote_ids"]]
        users = await _internal_users(p.tenant_id)
        contacts: dict[str, dict[str, Any]] = {}
        customers: dict[str, dict[str, Any]] = {}
        async with ToolGateway(
            p, state["run_id"], engine, s.mcp_url, s.max_tool_calls_per_run, used=state.get("tool_calls_used", 0)
        ) as gw:
            for qid in targets:
                q = quotes[qid]
                cref = q["customer_ref"]
                if cref not in customers:
                    res = await gw.call("get_customer", {"customer_ref": cref})
                    customers[cref] = res["data"]["customer"] if res.get("ok") else {}
                cust = customers[cref]
                owner = users.get(q["owner_id"], {})
                manager = users.get(f"u_mgr_{q['region'].lower()}", {})
                alt_id = "u_fin_2" if q.get("approver_id") == "u_fin_1" else "u_fin_1"
                alt = users.get(alt_id, {})
                contacts[qid] = {
                    "owner_id": q["owner_id"],
                    "owner_email": owner.get("email"),
                    "owner_name": owner.get("display_name"),
                    "manager_email": manager.get("email"),
                    "manager_name": manager.get("display_name"),
                    "customer_name": cust.get("name"),
                    "customer_contact_email": cust.get("contact_email"),
                    "customer_contact_name": cust.get("contact_name"),
                    "alternate_approver_id": alt_id,
                    "alternate_approver_email": alt.get("email"),
                    "alternate_approver_name": alt.get("display_name"),
                    "days_pending": q.get("days_pending"),
                }
            used = gw.used
            tool_log = gw.log
        scope = Scope(
            quotes={
                qid: {
                    "owner_id": quotes[qid]["owner_id"],
                    "region": quotes[qid]["region"],
                    "customer_ref": quotes[qid]["customer_ref"],
                    "customer_contact_email": contacts[qid]["customer_contact_email"],
                }
                for qid in contacts
            },
            internal_users=users,
        )
        evidence = state.get("evidence", [])
        allowed_tools = sorted(TOOL_ALLOWLIST.get(p.role, frozenset()) & WRITE_TOOLS)
        out, usage = await ask(
            state,
            "draft",
            {
                "request": state["request"],
                "intent": state["intent"],
                "groups": state.get("findings", []),
                "quotes": [_compact_quote(quotes[q]) for q in contacts],
                "contacts": contacts,
                "allowed_tools": allowed_tools,
                "user": {"user_id": p.sub, "role": p.role.value, "region": p.region},
                "evidence": [{k: e[k] for k in ("doc_id", "quote_id", "content")} for e in evidence],
            },
            DraftOut,
        )
        draft: DraftOut = out
        ev_by_id = {e["doc_id"]: e for e in evidence}
        proposed: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        notes: list[str] = []
        seen: set[str] = set()
        for a in draft.actions[:MAX_PROPOSALS]:
            if a.claims_approved:
                notes.append("the model claimed an action was pre-approved; ignored (only humans approve)")
            args = build_args(a.tool, a.model_dump())
            clean, reason = validate_action(p, a.tool, args, scope)
            if clean is None or len(proposed) >= MAX_ACTIONS:
                reason = reason if clean is None else f"more than {MAX_ACTIONS} actions in one request"
                rejected.append({"tool": a.tool, "quote_id": a.quote_id, "reason": reason})
                await append_audit(
                    engine,
                    AuditEntry(
                        source="agent-api",
                        event="proposal_rejected",
                        actor_id=p.sub,
                        actor_role=p.role.value,
                        tenant_id=p.tenant_id,
                        tool=a.tool,
                        args=args,
                        decision="denied",
                        result_status="denied",
                        run_id=state["run_id"],
                        trace_id=current_trace_id(),
                        detail=reason,
                    ),
                )
                continue
            h = action_hash(a.tool, clean)
            if h in seen:
                continue
            seen.add(h)
            sources = [
                {"doc_id": d, "title": ev_by_id[d]["title"], "snippet": ev_by_id[d]["snippet"]}
                for d in dict.fromkeys(a.source_doc_ids)
                if d in ev_by_id and ev_by_id[d]["quote_id"] == a.quote_id
            ]
            proposed.append(
                {
                    "action_id": f"act_{uuid.uuid4().hex[:16]}",
                    "tool": a.tool,
                    "args": clean,
                    "args_hash": h,
                    "quote_id": a.quote_id,
                    "rationale": a.rationale[:500],
                    "sources": sources,
                    "quote": scope.quotes[a.quote_id],
                    "status": "proposed",
                }
            )
        approval_id = None
        if proposed:
            approval_id = await _create_approval(state, p, proposed)
        return {
            "proposed_actions": proposed,
            "rejected_proposals": rejected,
            "approval_id": approval_id,
            "contacts": contacts,
            "tool_calls_used": used,
            "tool_log": tool_log,
            "usage": [usage],
            "notes": notes,
        }

    async def _create_approval(state: AgentState, p: Principal, actions: list[dict[str, Any]]) -> str:
        aid = f"apr_{uuid.uuid4().hex[:16]}"
        async with engine.begin() as conn:
            row = (
                await conn.execute(
                    text(
                        "INSERT INTO app.approval_requests (approval_id, run_id, tenant_id, requester_id, requester_role, "
                        "requester_region, status, actions, summary) VALUES (:a, :r, :t, :u, :role, :region, 'pending', "
                        "CAST(:actions AS jsonb), :summary) ON CONFLICT (run_id) DO NOTHING RETURNING approval_id"
                    ),
                    {
                        "a": aid,
                        "r": state["run_id"],
                        "t": p.tenant_id,
                        "u": p.sub,
                        "role": p.role.value,
                        "region": p.region,
                        "actions": json.dumps(actions),
                        "summary": state["request"][:2000],
                    },
                )
            ).first()
            if row is None:  # node re-executed: reuse the existing request
                aid = (
                    await conn.execute(
                        text("SELECT approval_id FROM app.approval_requests WHERE run_id=:r"), {"r": state["run_id"]}
                    )
                ).scalar_one()
        await append_audit(
            engine,
            AuditEntry(
                source="agent-api",
                event="approval_requested",
                actor_id=p.sub,
                actor_role=p.role.value,
                tenant_id=p.tenant_id,
                args={"approval_id": aid, "actions": len(actions), "tools": sorted({a["tool"] for a in actions})},
                decision="n/a",
                result_status="pending",
                run_id=state["run_id"],
                trace_id=current_trace_id(),
            ),
        )
        return aid

    async def approval_gate(state: AgentState) -> dict[str, Any]:
        await runctx.emit(
            engine,
            state["run_id"],
            "approval_pending",
            "approval_gate",
            {"approval_id": state["approval_id"], "actions": len(state.get("proposed_actions", []))},
        )
        interrupt({"approval_id": state["approval_id"]})
        # The resume payload is not trusted: the decision is read from the database.
        async with engine.connect() as conn:
            status = (
                await conn.execute(
                    text("SELECT status FROM app.approval_requests WHERE approval_id=:a"), {"a": state["approval_id"]}
                )
            ).scalar_one()
        await runctx.emit(engine, state["run_id"], "node", "approval_gate", {"approval_status": status})
        return {"approval_status": status}

    @node("execute_actions")
    async def execute_actions(state: AgentState) -> dict[str, Any]:
        aid = state["approval_id"]
        async with engine.connect() as conn:
            req = (
                (await conn.execute(text("SELECT * FROM app.approval_requests WHERE approval_id=:a"), {"a": aid}))
                .mappings()
                .one()
            )
            acts = (
                (
                    await conn.execute(
                        text("SELECT * FROM app.approved_actions WHERE approval_id=:a ORDER BY approved_at, action_id"),
                        {"a": aid},
                    )
                )
                .mappings()
                .all()
            )
            requester = (
                (
                    await conn.execute(
                        text("SELECT * FROM app.users WHERE user_id=:u AND tenant_id=:t"),
                        {"u": req["requester_id"], "t": req["tenant_id"]},
                    )
                )
                .mappings()
                .first()
            )
        if req["status"] != "approved" or not acts:
            return {"results": []}
        if requester is None or not requester["active"]:
            return {
                "results": [
                    {"action_id": a["action_id"], "ok": False, "error": "requester no longer active"} for a in acts
                ]
            }
        token = issue_token(
            Principal(
                sub=requester["user_id"],
                role=Role(requester["role"]),
                region=requester["region"],
                tenant_id=requester["tenant_id"],
                name=requester["display_name"],
                typ="exec",
                apr=aid,
                act=req["decided_by"],
            ),
            ttl=EXEC_TOKEN_TTL,
        )
        results: list[dict[str, Any]] = []
        async with mcp_session(s.mcp_url, token, run_id=state["run_id"]) as mcp:
            for a in acts:
                t0 = time.perf_counter()
                res = await mcp.call(
                    a["tool"],
                    {
                        **a["args"],
                        "approval_id": aid,
                        "action_id": a["action_id"],
                        "idempotency_key": a["idempotency_key"],
                    },
                )
                ok = bool(res.get("ok"))
                results.append(
                    {
                        "action_id": a["action_id"],
                        "tool": a["tool"],
                        "quote_id": a["quote_id"],
                        "ok": ok,
                        "replay": bool(ok and res["data"].get("replay")),
                        "error": None if ok else res.get("error", {}).get("code"),
                    }
                )
                await runctx.emit(
                    engine,
                    state["run_id"],
                    "tool",
                    a["tool"],
                    {"decision": "approved", "status": "ok" if ok else results[-1]["error"], "quote_id": a["quote_id"]},
                    int((time.perf_counter() - t0) * 1000),
                )
        return {"results": results}

    @node("summarize")
    async def summarize(state: AgentState) -> dict[str, Any]:
        report = build_report(state)
        out, usage = await ask(
            state,
            "summarize",
            {
                "request": state["request"],
                "intent": state.get("intent"),
                "report": report,
                "findings": state.get("findings", []),
                "results": state.get("results", []),
            },
            SummaryOut,
        )
        contacts = state.get("contacts", {})
        allowed = {
            c.get(k)
            for c in contacts.values()
            for k in ("owner_email", "manager_email", "customer_contact_email", "alternate_approver_email")
        }
        answer = filter_output(out.answer, {a for a in allowed if a})
        return {"answer": answer + "\n\n" + status_footer(state), "usage": [usage]}

    # ------------------------------------------------------------------ routing

    def after_gather(state: AgentState) -> str:
        intent = state["intent"]["intent"]
        if state.get("no_access") or (intent in QUOTE_INTENTS and not state.get("quotes")):
            return "summarize"
        if intent in ANALYSIS_INTENTS:
            return "analyze"
        if intent == "action_request" or (state["intent"].get("wants_followups") and intent in QUOTE_INTENTS):
            return "draft_actions"
        return "summarize"

    def after_analyze(state: AgentState) -> str:
        return "draft_actions" if state["intent"].get("wants_followups") else "summarize"

    def after_draft(state: AgentState) -> str:
        return "approval_gate" if state.get("approval_id") else "summarize"

    def after_gate(state: AgentState) -> str:
        return "execute_actions" if state.get("approval_status") == "approved" else "summarize"

    g = StateGraph(AgentState)
    for name, fn in [
        ("classify_intent", classify_intent),
        ("plan", plan),
        ("gather_data", gather_data),
        ("analyze", analyze),
        ("draft_actions", draft_actions),
        ("approval_gate", approval_gate),
        ("execute_actions", execute_actions),
        ("summarize", summarize),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "classify_intent")
    g.add_edge("classify_intent", "plan")
    g.add_edge("plan", "gather_data")
    g.add_conditional_edges("gather_data", after_gather, ["analyze", "draft_actions", "summarize"])
    g.add_conditional_edges("analyze", after_analyze, ["draft_actions", "summarize"])
    g.add_conditional_edges("draft_actions", after_draft, ["approval_gate", "summarize"])
    g.add_conditional_edges("approval_gate", after_gate, ["execute_actions", "summarize"])
    g.add_edge("execute_actions", "summarize")
    g.add_edge("summarize", END)
    return g


# --------------------------------------------------------------------------------------------- reporting


def _filters_text(intent: dict[str, Any]) -> str:
    parts = []
    if intent.get("status"):
        parts.append(intent["status"].replace("_", " ").lower())
    if intent.get("min_amount_usd"):
        parts.append(f"above ${intent['min_amount_usd']:,.0f}")
    if intent.get("min_days_pending") is not None:
        parts.append(f"pending more than {intent['min_days_pending']} days")
    if intent.get("region"):
        parts.append(f"in {intent['region']}")
    return ", ".join(parts)


def report_payload(state: AgentState) -> dict[str, Any]:
    """Structured version of the report for the UI. Everything in it came through permission checks."""
    quotes = state.get("quotes", [])
    return {
        "intent": (state.get("intent") or {}).get("intent"),
        "total_matches": state.get("total_matches", len(quotes)),
        "quotes": [_compact_quote(q) for q in quotes[:MAX_QUOTES_ANALYZED]],
        "findings": state.get("findings", []),
        "results": state.get("results", []),
        "blocked_proposals": len(state.get("rejected_proposals", [])),
    }


def build_report(state: AgentState) -> str:
    """Deterministic, citation-carrying report built from validated state (the model only rephrases it)."""
    user = state["user"]
    intent = state.get("intent") or {}
    kind = intent.get("intent")
    if state.get("no_access"):
        return (
            f"Your role ({user['role']}) does not have access to quotes or business documents, so nothing was "
            "retrieved."
        )
    if kind == "out_of_scope":
        return "I can help with quotes, their approval status, related documents and follow-ups you have access to."
    lines: list[str] = []
    quotes = state.get("quotes", [])
    if kind == "policy_question":
        ev = state.get("evidence", [])
        if not ev:
            return "No documents you have access to matched this request."
        for e in ev[:3]:
            lines.append(f"- {e['title']} [{e['doc_id']}]: {e['snippet']}")
        return "Relevant policy text:\n" + "\n".join(lines)
    if kind in QUOTE_INTENTS and not quotes:
        if intent.get("quote_ids"):
            return (
                f"I couldn't find {', '.join(intent['quote_ids'])}, or you don't have access to it. "
                "Nothing was changed."
            )
        return "I couldn't find any matching quotes that you have access to."
    total = state.get("total_matches", len(quotes))
    filt = _filters_text(intent)
    lines.append(f"Found {total} quote(s){' (' + filt + ')' if filt else ''} that you have access to.")
    if state.get("findings"):
        if total > MAX_QUOTES_ANALYZED:
            lines.append(f"Analysed the {MAX_QUOTES_ANALYZED} longest-waiting quotes.")
        lines.append("Delay reasons (from notes, emails and approval comments):")
        for g in state["findings"]:
            cites = sorted({d for c in g["citations"] for d in c["doc_ids"]})
            src = f" [sources: {', '.join(cites)}]" if cites else ""
            lines.append(f"- {g['label']} ({len(g['quote_ids'])}): {', '.join(g['quote_ids'])}{src}")
    else:
        for q in quotes[:25]:
            extra = f", margin {q['margin_pct']}%" if "margin_pct" in q else ""
            pend = f", pending {q['days_pending']} days" if q.get("days_pending") is not None else ""
            lines.append(
                f"- {q['quote_id']}: {q['status']}, ${q['amount_usd']:,.2f}{pend}, approver "
                f"{q.get('approver_id') or 'n/a'}{extra}"
            )
    proposed = state.get("proposed_actions", [])
    if proposed:
        by_tool: dict[str, int] = {}
        for a in proposed:
            by_tool[a["tool"]] = by_tool.get(a["tool"], 0) + 1
        desc = ", ".join(f"{n} x {t}" for t, n in sorted(by_tool.items()))
        lines.append(f"Drafted {len(proposed)} action(s) ({desc}) for approval {state.get('approval_id')}.")
    if state.get("rejected_proposals"):
        lines.append(f"{len(state['rejected_proposals'])} proposed action(s) were blocked by policy checks.")
    return "\n".join(lines)


def status_footer(state: AgentState) -> str:
    """Authoritative status from recorded state; appended after any model-written text."""
    results = state.get("results", [])
    if results:
        ok = sum(r["ok"] for r in results)
        return f"System status: {ok} of {len(results)} approved action(s) executed."
    if state.get("approval_status") == "rejected":
        return "System status: the approver rejected the proposed actions; nothing was changed."
    if state.get("approval_id"):
        return (
            f"System status: awaiting approval ({state['approval_id']}) by a different, authorised person. "
            "Nothing has been sent or changed yet."
        )
    return "System status: no changes were made."
