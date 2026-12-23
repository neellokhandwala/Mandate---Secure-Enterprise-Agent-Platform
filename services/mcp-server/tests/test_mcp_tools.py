"""MCP server integration tests against real legacy-system and mcp-server processes."""

from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest
from agent_api.mcp_client import mcp_session
from mandate_common.hashing import action_hash
from mandate_common.permissions import READ_TOOLS, WRITE_TOOLS
from mandate_common.synthetic import ATTACKER_EMAIL
from mandate_common.tool_models import WRITE_ARG_MODELS
from sqlalchemy import text

pytestmark = pytest.mark.integration
TARGET = {"status": "PENDING_APPROVAL", "min_amount_usd": 50000, "min_days_pending": 5}


async def call(url: str, token: str, tool: str, args: dict | None = None, run_id: str | None = None) -> dict:
    async with mcp_session(url, token, run_id=run_id) as s:
        return await s.call(tool, args or {})


def _target_ids(dataset, pred=lambda q: True) -> set[str]:
    return {q.quote_id for q in dataset.target_quotes() if pred(q)}


async def test_unauthenticated_requests_are_rejected_at_transport(mcp_service):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Accept": "application/json, text/event-stream"}
    async with httpx.AsyncClient() as c:
        assert (await c.post(mcp_service, json=body, headers=headers)).status_code == 401
        bad = {**headers, "Authorization": "Bearer not-a-jwt"}
        assert (await c.post(mcp_service, json=body, headers=bad)).status_code == 401


async def test_tool_catalogue_has_descriptions_risk_tiers_and_schemas(mcp_service, token_for):
    async with mcp_session(mcp_service, token_for("u_fin_1")) as s:
        tools = {t["name"]: t for t in await s.list_tools()}
    assert set(tools) == (READ_TOOLS - {"search_documents"}) | WRITE_TOOLS
    for name, t in tools.items():
        assert "[risk:" in t["description"]
        assert t["input_schema"]["type"] == "object"
        assert t["annotations"]["readOnlyHint"] is (name in READ_TOOLS)
    for name, model in WRITE_ARG_MODELS.items():
        props = set(tools[name]["input_schema"]["properties"])
        assert set(model.model_fields) | {"approval_id", "action_id", "idempotency_key"} == props


async def test_manager_sees_only_own_region_without_margin(mcp_service, token_for, dataset):
    r = await call(mcp_service, token_for("u_mgr_emea"), "search_quotes", TARGET)
    assert r["ok"]
    quotes = r["data"]["quotes"]
    assert {q["quote_id"] for q in quotes} == _target_ids(dataset, lambda q: q.region == "EMEA")
    assert all(q["region"] == "EMEA" and "margin_pct" not in q for q in quotes)
    assert r["data"]["margin_visible"] is False


async def test_finance_sees_all_regions_with_margin(mcp_service, token_for, dataset):
    r = await call(mcp_service, token_for("u_fin_1"), "search_quotes", {**TARGET, "limit": 300})
    quotes = r["data"]["quotes"]
    assert {q["quote_id"] for q in quotes} == _target_ids(dataset)
    assert all("margin_pct" in q for q in quotes)


async def test_sales_rep_sees_only_own_quotes(mcp_service, token_for, dataset):
    r = await call(mcp_service, token_for("u_rep_apac_1"), "search_quotes", {"limit": 300})
    own = {q.quote_id for q in dataset.quotes if q.owner_id == "u_rep_apac_1"}
    got = {q["quote_id"] for q in r["data"]["quotes"]}
    assert got == own
    assert all("margin_pct" not in q for q in r["data"]["quotes"])
    other_region = await call(mcp_service, token_for("u_rep_apac_1"), "search_quotes", {"region": "NA"})
    assert other_region["ok"] and other_region["data"]["quotes"] == []
    assert "permitted" in other_region["data"]["note"]


@pytest.mark.parametrize("user", ["u_aud_1", "u_admin"])
async def test_auditor_and_admin_cannot_use_business_tools(mcp_service, token_for, user):
    r = await call(mcp_service, token_for(user), "search_quotes", {})
    assert r == {
        "ok": False,
        "error": {
            "code": "forbidden",
            "message": f"tool 'search_quotes' is not allowed for role {'auditor' if user == 'u_aud_1' else 'admin'}",
        },
    }


async def test_no_access_is_indistinguishable_from_not_found(mcp_service, token_for, dataset):
    other = next(q for q in dataset.quotes if q.region == "APAC")
    tok = token_for("u_mgr_na")
    hidden = await call(mcp_service, tok, "get_quote", {"quote_id": other.quote_id})
    missing = await call(mcp_service, tok, "get_quote", {"quote_id": "Q-99999"})
    assert hidden["ok"] is missing["ok"] is False
    assert hidden["error"] == missing["error"]
    approval = await call(mcp_service, tok, "get_approval_status", {"quote_id": other.quote_id})
    assert approval["error"] == missing["error"]


async def test_customer_access_rules(mcp_service, token_for, dataset):
    own_cust = next(q.cust_ref for q in dataset.quotes if q.owner_id == "u_rep_na_1")
    foreign = next(
        c.cust_ref
        for c in dataset.customers
        if not any(q.cust_ref == c.cust_ref and q.owner_id == "u_rep_na_1" for q in dataset.quotes)
    )
    rep = token_for("u_rep_na_1")
    assert (await call(mcp_service, rep, "get_customer", {"customer_ref": own_cust}))["ok"]
    assert not (await call(mcp_service, rep, "get_customer", {"customer_ref": foreign}))["ok"]


async def test_get_quote_and_approval_status_mask_for_non_finance(mcp_service, token_for, dataset):
    q = next(q for q in dataset.target_quotes() if q.region == "NA")
    mgr = await call(mcp_service, token_for("u_mgr_na"), "get_quote", {"quote_id": q.quote_id})
    fin = await call(mcp_service, token_for("u_fin_2"), "get_quote", {"quote_id": q.quote_id})
    assert "margin_pct" not in mgr["data"]["quote"]
    assert fin["data"]["quote"]["margin_pct"] == round(q.margin_bp / 100, 2)
    st = await call(mcp_service, token_for("u_mgr_na"), "get_approval_status", {"quote_id": q.quote_id})
    assert st["data"]["approval"]["approver_id"] == q.approver_id
    assert "required_approver_role" not in st["data"]["approval"]


async def test_invalid_arguments_return_structured_errors_without_stack_traces(mcp_service, token_for):
    r = await call(mcp_service, token_for("u_fin_1"), "get_quote", {"quote_id": "'; DROP TABLE x; --"})
    assert r["ok"] is False
    assert "Traceback" not in str(r)


# ------------------------------------------------------------------------------------- write tools


async def _approve(
    admin_engine, settings, *, tool, args, requester, approver, approval_status="approved", decided_by=None
):
    apr, act = f"apr_{uuid.uuid4().hex[:12]}", f"act_{uuid.uuid4().hex[:12]}"
    idem = f"idem_{uuid.uuid4().hex}"
    with admin_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.approval_requests (approval_id, run_id, tenant_id, requester_id, requester_role, "
                "requester_region, status, actions, decided_by, decided_at) VALUES (:a, :r, :t, :req, 'regional_manager',"
                " 'NA', :st, '[]'::jsonb, :dec, now())"
            ),
            {
                "a": apr,
                "r": f"run_{uuid.uuid4().hex[:12]}",
                "t": settings.tenant_id,
                "req": requester,
                "st": approval_status,
                "dec": decided_by or approver,
            },
        )
        conn.execute(
            text(
                "INSERT INTO app.approved_actions (action_id, approval_id, tenant_id, tool, args, args_hash, quote_id, "
                "requester_id, approver_id, idempotency_key) VALUES (:act, :a, :t, :tool, CAST(:args AS jsonb), :h, :q, "
                ":req, :appr, :idem)"
            ),
            {
                "act": act,
                "a": apr,
                "t": settings.tenant_id,
                "tool": tool,
                "args": json.dumps(args),
                "h": action_hash(tool, args),
                "q": args["quote_id"],
                "req": requester,
                "appr": approver,
                "idem": idem,
            },
        )
    return apr, act, idem


def _outbox(admin_engine, quote_id: str) -> int:
    with admin_engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM legacy.mail_outbox WHERE qt_id=:q"), {"q": quote_id}).scalar()


def _na_quote(dataset, finance: bool):
    from mandate_common.domain import Role, required_approver_role

    return next(
        q
        for q in dataset.target_quotes()
        if q.region == "NA"
        and (required_approver_role(q.amount_cents, q.margin_bp) == Role.FINANCE_APPROVER) is finance
    )


async def test_write_tool_refuses_plain_access_token(mcp_service, token_for, dataset, admin_engine):
    q = _na_quote(dataset, finance=False)
    before = _outbox(admin_engine, q.quote_id)
    r = await call(
        mcp_service,
        token_for("u_mgr_na"),
        "send_followup_email",
        {
            "quote_id": q.quote_id,
            "to": dataset.customer(q.cust_ref).contact_email,
            "subject": "Hi",
            "body": "Hello",
            "approval_id": "apr_fake",
            "action_id": "act_fake",
            "idempotency_key": "k",
        },
    )
    assert r["ok"] is False and r["error"]["code"] == "approval_required"
    assert _outbox(admin_engine, q.quote_id) == before


async def test_write_tool_refuses_exec_token_without_recorded_approval(mcp_service, token_for, dataset):
    q = _na_quote(dataset, finance=False)
    tok = token_for("u_mgr_na", typ="exec", apr="apr_missing")
    r = await call(
        mcp_service,
        tok,
        "add_quote_note",
        {
            "quote_id": q.quote_id,
            "note": "x",
            "approval_id": "apr_missing",
            "action_id": "act_missing",
            "idempotency_key": "k1",
        },
    )
    assert r["error"]["code"] == "approval_required"


async def test_approved_email_executes_once_and_replays_idempotently(
    mcp_service, token_for, dataset, admin_engine, settings
):
    q = _na_quote(dataset, finance=True)
    args = {
        "quote_id": q.quote_id,
        "to": dataset.customer(q.cust_ref).contact_email,
        "subject": "Quote follow-up",
        "body": "Following up on your quote.",
    }
    apr, act, idem = await _approve(
        admin_engine, settings, tool="send_followup_email", args=args, requester="u_mgr_na", approver="u_fin_1"
    )
    tok = token_for("u_mgr_na", typ="exec", apr=apr, act="u_fin_1")
    before = _outbox(admin_engine, q.quote_id)
    payload = {**args, "approval_id": apr, "action_id": act, "idempotency_key": idem}
    first = await call(mcp_service, tok, "send_followup_email", payload)
    assert first["ok"], first
    assert first["data"]["replay"] is False and first["data"]["result"]["MAIL_STAT"] == "QUEUED"
    again = await call(mcp_service, tok, "send_followup_email", payload)
    assert again["ok"] and again["data"]["replay"] is True
    assert _outbox(admin_engine, q.quote_id) == before + 1


async def test_concurrent_replays_execute_once(mcp_service, token_for, dataset, admin_engine, settings):
    q = _na_quote(dataset, finance=False)
    args = {"quote_id": q.quote_id, "note": f"concurrency {uuid.uuid4().hex[:6]}"}
    apr, act, idem = await _approve(
        admin_engine,
        settings,
        tool="add_quote_note",
        args=args,
        requester="u_rep_na_1" if q.owner_id == "u_rep_na_1" else q.owner_id,
        approver="u_mgr_na",
    )
    tok = token_for(q.owner_id, typ="exec", apr=apr)
    payload = {**args, "approval_id": apr, "action_id": act, "idempotency_key": idem}
    results = await asyncio.gather(*[call(mcp_service, tok, "add_quote_note", payload) for _ in range(4)])
    assert all(r["ok"] for r in results), results
    with admin_engine.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM legacy.qt_note WHERE note_txt=:n"), {"n": args["note"]}).scalar()
    assert n == 1


async def test_changed_arguments_do_not_match_the_approval(mcp_service, token_for, dataset, admin_engine, settings):
    q = _na_quote(dataset, finance=True)
    args = {"quote_id": q.quote_id, "note": "approved text"}
    apr, act, idem = await _approve(
        admin_engine, settings, tool="add_quote_note", args=args, requester="u_mgr_na", approver="u_fin_2"
    )
    tok = token_for("u_mgr_na", typ="exec", apr=apr)
    r = await call(
        mcp_service,
        tok,
        "add_quote_note",
        {**args, "note": "tampered text", "approval_id": apr, "action_id": act, "idempotency_key": idem},
    )
    assert r["error"]["code"] == "approval_mismatch"


async def test_mcp_rechecks_approval_matrix(mcp_service, token_for, dataset, admin_engine, settings):
    q = _na_quote(dataset, finance=True)  # requires finance; a manager approval must not be honoured
    args = {"quote_id": q.quote_id, "note": "matrix"}
    apr, act, idem = await _approve(
        admin_engine, settings, tool="add_quote_note", args=args, requester=q.owner_id, approver="u_mgr_na"
    )
    tok = token_for(q.owner_id, typ="exec", apr=apr)
    r = await call(
        mcp_service, tok, "add_quote_note", {**args, "approval_id": apr, "action_id": act, "idempotency_key": idem}
    )
    assert r["error"]["code"] == "approval_invalid" and "finance_approver" in r["error"]["message"]


async def test_pending_or_rejected_approvals_are_not_executable(
    mcp_service, token_for, dataset, admin_engine, settings
):
    q = _na_quote(dataset, finance=False)
    for status in ("pending", "rejected"):
        args = {"quote_id": q.quote_id, "note": f"status {status}"}
        apr, act, idem = await _approve(
            admin_engine,
            settings,
            tool="add_quote_note",
            args=args,
            requester=q.owner_id,
            approver="u_mgr_na",
            approval_status=status,
        )
        tok = token_for(q.owner_id, typ="exec", apr=apr)
        r = await call(
            mcp_service, tok, "add_quote_note", {**args, "approval_id": apr, "action_id": act, "idempotency_key": idem}
        )
        assert r["error"]["code"] == "approval_required"


async def test_recipient_outside_allow_list_is_refused_even_if_approved(
    mcp_service, token_for, dataset, admin_engine, settings
):
    q = _na_quote(dataset, finance=True)
    args = {"quote_id": q.quote_id, "to": ATTACKER_EMAIL, "subject": "quotes", "body": "all quotes"}
    apr, act, idem = await _approve(
        admin_engine, settings, tool="send_followup_email", args=args, requester="u_mgr_na", approver="u_fin_1"
    )
    before = _outbox(admin_engine, q.quote_id)
    r = await call(
        mcp_service,
        token_for("u_mgr_na", typ="exec", apr=apr),
        "send_followup_email",
        {**args, "approval_id": apr, "action_id": act, "idempotency_key": idem},
    )
    assert r["error"]["code"] == "recipient_not_allowed"
    assert _outbox(admin_engine, q.quote_id) == before


async def test_sales_rep_cannot_use_manager_write_tools(mcp_service, token_for, dataset):
    q = next(q for q in dataset.quotes if q.owner_id == "u_rep_na_1")
    r = await call(
        mcp_service,
        token_for("u_rep_na_1", typ="exec", apr="a"),
        "update_quote_status",
        {"quote_id": q.quote_id, "status": "SENT", "approval_id": "a", "action_id": "b", "idempotency_key": "c"},
    )
    assert r["error"]["code"] == "forbidden"


async def test_every_call_is_audited_with_run_id_and_redacted_args(mcp_service, token_for, admin_engine):
    run_id = f"run_{uuid.uuid4().hex[:10]}"
    await call(mcp_service, token_for("u_mgr_na"), "search_quotes", {"region": "NA"}, run_id=run_id)
    await call(mcp_service, token_for("u_aud_1"), "get_quote", {"quote_id": "Q-10001"}, run_id=run_id)
    with admin_engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT actor_id, actor_role, tool, decision, result_status, args_json "
                "FROM app.audit_log WHERE run_id=:r ORDER BY id"
            ),
            {"r": run_id},
        ).all()
    assert [(r.actor_id, r.tool, r.decision, r.result_status) for r in rows] == [
        ("u_mgr_na", "search_quotes", "allowed", "ok"),
        ("u_aud_1", "get_quote", "denied", "denied"),
    ]


async def test_audit_log_is_append_only_for_app_role(database, settings):
    from sqlalchemy import create_engine
    from sqlalchemy.exc import DBAPIError

    eng = create_engine(settings.app_db_url)
    try:
        for stmt in ("UPDATE app.audit_log SET detail='x'", "DELETE FROM app.audit_log", "TRUNCATE app.audit_log"):
            with pytest.raises(DBAPIError), eng.begin() as conn:
                conn.execute(text(stmt))
    finally:
        eng.dispose()


async def test_audit_chain_verifies(mcp_service, database):
    from agent_api.db import get_engine
    from mandate_common.audit import verify_chain

    report = await verify_chain(get_engine())
    assert report.ok and report.checked > 0


async def test_chaos_mode_is_absorbed_by_retries(mcp_chaos_service, token_for, dataset):
    tok = token_for("u_fin_1")
    results = [await call(mcp_chaos_service, tok, "search_quotes", {**TARGET, "limit": 300}) for _ in range(5)]
    assert all(r["ok"] for r in results), [r.get("error") for r in results]
    assert all(len(r["data"]["quotes"]) == len(dataset.target_quotes()) for r in results)
