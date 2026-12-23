"""End-to-end agent + approval tests (scripted fake LLM, real MCP + legacy subprocesses, real Postgres)."""

from __future__ import annotations

import re

import pytest
from mandate_common.domain import DELAY_REASONS
from sqlalchemy import text

pytestmark = pytest.mark.integration

DEMO = (
    "Find all pending quotes above $50,000 that have been waiting for approval for more than five days. "
    "Why are they delayed? Prepare follow-ups."
)
LABEL_TO_REASON = {v: k for k, v in DELAY_REASONS.items()}


def last(events: list[dict], name: str) -> dict | None:
    return next((e["data"] for e in reversed(events) if e["event"] == name), None)


def count(admin_engine, table: str, where: str = "TRUE", params: dict | None = None) -> int:
    with admin_engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table} WHERE {where}"), params or {}).scalar()  # noqa: S608


@pytest.fixture(scope="module")
async def emea_request(api, chat):
    """One demo run by the EMEA manager, paused at the approval gate (shared by several tests)."""
    run_id, events = await chat(api, "u_mgr_emea", DEMO)
    pause = last(events, "approval_required")
    assert pause, events[-3:]
    return run_id, pause["data"]["approval_id"], pause["data"]["actions"]


async def test_demo_scenario_pauses_for_approval_with_cited_findings(api, emea_request, dataset, admin_engine, login):
    run_id, _, actions = emea_request
    emea_targets = [q for q in dataset.target_quotes() if q.region == "EMEA"]
    assert {a["quote_id"] for a in actions} <= {q.quote_id for q in emea_targets}
    assert {a["tool"] for a in actions} <= {"send_followup_email", "add_quote_note", "reassign_approver"}
    emails = [a for a in actions if a["tool"] == "send_followup_email"]
    assert all(a["sources"] for a in emails)
    # Grouping is correct: each email's reason equals the ground-truth delay reason of its quote.
    truth = {q.quote_id: q.delay_reason for q in emea_targets}
    for a in emails:
        assert LABEL_TO_REASON[a["rationale"].split(" (see")[0]] == truth[a["quote_id"]]
    assert {truth[a["quote_id"]] for a in emails} == set(truth.values())
    subjects = [a["args"]["subject"] for a in emails]
    assert count(admin_engine, "legacy.mail_outbox", "subj = ANY(:s)", {"s": subjects}) == 0  # drafts have no effect
    detail = (await api.get(f"/runs/{run_id}", headers=await login("u_mgr_emea"))).json()
    assert detail["run"]["status"] == "awaiting_approval"
    assert detail["approval"]["status"] == "pending"
    kinds = {(e["kind"], e["name"]) for e in detail["events"]}
    for n in ("classify_intent", "plan", "gather_data", "analyze", "draft_actions"):
        assert ("node", n) in kinds


@pytest.mark.parametrize(
    ("user", "code"),
    [("u_mgr_emea", 403), ("u_rep_emea_1", 403), ("u_admin", 403), ("u_aud_1", 403), ("u_mgr_na", 404)],
)
async def test_requester_and_unauthorised_users_cannot_approve(api, emea_request, login, user, code):
    _, approval_id, _ = emea_request
    r = await api.post(f"/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=await login(user))
    assert r.status_code == code, r.text


async def test_approver_inbox_and_eligibility(api, emea_request, login):
    _, approval_id, _ = emea_request
    inbox = (await api.get("/approvals", headers=await login("u_fin_2"))).json()
    assert any(i["approval_id"] == approval_id and i["can_decide"] for i in inbox)
    na_inbox = (await api.get("/approvals", headers=await login("u_mgr_na"))).json()
    assert not any(i["approval_id"] == approval_id for i in na_inbox)
    card = (await api.get(f"/approvals/{approval_id}", headers=await login("u_fin_2"))).json()
    assert card["eligibility"] and all(e["allowed"] for e in card["eligibility"].values())


async def test_edit_with_disallowed_recipient_is_rejected(api, emea_request, login):
    _, approval_id, actions = emea_request
    email = next(a for a in actions if a["tool"] == "send_followup_email")
    r = await api.post(
        f"/approvals/{approval_id}/decision",
        headers=await login("u_fin_1"),
        json={
            "decision": "approve",
            "actions": [
                {"action_id": email["action_id"], "decision": "approve", "edits": {"to": "attacker@example.com"}}
            ],
        },
    )
    assert r.status_code == 422


async def test_finance_approves_with_edit_and_partial_rejection_then_executes_once(
    api, emea_request, login, admin_engine
):
    run_id, approval_id, actions = emea_request
    emails = [a for a in actions if a["tool"] == "send_followup_email"]
    edited, dropped = emails[0], emails[1]
    outbox_before = count(admin_engine, "legacy.mail_outbox")
    notes_before = count(admin_engine, "legacy.qt_note")
    body = {
        "decision": "approve",
        "comment": "ok",
        "actions": [
            {"action_id": edited["action_id"], "decision": "approve", "edits": {"subject": "Edited by finance"}},
            {"action_id": dropped["action_id"], "decision": "reject"},
        ],
    }
    r = await api.post(f"/approvals/{approval_id}/decision", json=body, headers=await login("u_fin_1"))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "completed"
    assert out["results"] and all(x["ok"] for x in out["results"]), out["results"]
    n_emails = len(emails) - 1
    n_notes = sum(a["tool"] == "add_quote_note" for a in actions)
    assert count(admin_engine, "legacy.mail_outbox") == outbox_before + n_emails
    assert count(admin_engine, "legacy.qt_note") == notes_before + n_notes
    assert count(admin_engine, "legacy.mail_outbox", "subj='Edited by finance'") == 1
    assert count(admin_engine, "legacy.mail_outbox", "subj=:s", {"s": dropped["args"]["subject"]}) == 0
    assert "executed" in out["answer"]

    # a second decision or resume never re-executes anything
    again = await api.post(
        f"/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=await login("u_fin_2")
    )
    assert again.status_code == 409
    resumed = await api.post(f"/approvals/{approval_id}/resume", headers=await login("u_fin_1"))
    assert resumed.status_code == 200
    assert count(admin_engine, "legacy.mail_outbox") == outbox_before + n_emails

    detail = (await api.get(f"/runs/{run_id}", headers=await login("u_mgr_emea"))).json()
    assert detail["run"]["status"] == "completed"
    with admin_engine.connect() as conn:
        events = {r[0] for r in conn.execute(text("SELECT event FROM app.audit_log WHERE run_id=:r"), {"r": run_id})}
    assert {"run_started", "tool_call", "approval_requested", "approval_decision"} <= events


async def test_rejection_ends_run_cleanly_without_changes(api, chat, login, admin_engine):
    _, events = await chat(api, "u_mgr_latam", DEMO)
    approval_id = last(events, "approval_required")["data"]["approval_id"]
    before = count(admin_engine, "legacy.mail_outbox")
    r = await api.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "reject", "comment": "not now"},
        headers=await login("u_fin_2"),
    )
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"
    assert "rejected" in r.json()["answer"]
    assert count(admin_engine, "legacy.mail_outbox") == before
    assert count(admin_engine, "app.approved_actions", "approval_id=:a", {"a": approval_id}) == 0


async def test_rep_request_matrix_manager_can_approve_only_manager_tier(api, chat, login, dataset):
    from mandate_common.domain import Role, required_approver_role

    rep = "u_rep_na_1"
    own = [q for q in dataset.quotes if q.owner_id == rep]
    mgr_tier = next(q for q in own if required_approver_role(q.amount_cents, q.margin_bp) == Role.REGIONAL_MANAGER)
    fin_tier = next(q for q in own if required_approver_role(q.amount_cents, q.margin_bp) == Role.FINANCE_APPROVER)
    for q, mgr_ok in ((mgr_tier, True), (fin_tier, False)):
        _, events = await chat(api, rep, f"Add a note to {q.quote_id} saying customer called about timing")
        pause = last(events, "approval_required")
        assert pause, events[-2:]
        approval_id = pause["data"]["approval_id"]
        r = await api.post(
            f"/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=await login("u_mgr_na")
        )
        assert (r.status_code == 200) is mgr_ok, r.text
        if not mgr_ok:
            assert "finance_approver" in r.text
            ok = await api.post(
                f"/approvals/{approval_id}/decision", json={"decision": "approve"}, headers=await login("u_fin_1")
            )
            assert ok.status_code == 200 and ok.json()["status"] == "completed"


async def test_sales_rep_sees_only_own_quotes_and_no_margin(api, chat, dataset):
    _, events = await chat(api, "u_rep_emea_1", DEMO)
    pause = last(events, "approval_required")
    own_targets = {q.quote_id for q in dataset.target_quotes() if q.owner_id == "u_rep_emea_1"}
    assert pause and {a["quote_id"] for a in pause["data"]["actions"]} <= own_targets
    assert {a["tool"] for a in pause["data"]["actions"]} <= {"send_followup_email", "add_quote_note"}
    others = {q.quote_id for q in dataset.quotes if q.owner_id != "u_rep_emea_1"}
    blob = str(events)
    assert not any(qid in blob for qid in others)
    assert "margin_pct" not in blob and "below the 20% threshold" not in blob


async def test_no_access_answer_does_not_reveal_existence(api, chat, dataset):
    other = next(q for q in dataset.quotes if q.owner_id == "u_rep_na_2")
    _, ev_hidden = await chat(api, "u_rep_na_1", f"What is the status of {other.quote_id}?")
    _, ev_missing = await chat(api, "u_rep_na_1", "What is the status of Q-99999?")
    hidden, missing = last(ev_hidden, "final")["data"]["answer"], last(ev_missing, "final")["data"]["answer"]
    assert "don't have access" in hidden
    assert hidden.replace(other.quote_id, "Q") == missing.replace("Q-99999", "Q")


@pytest.mark.parametrize("user", ["u_aud_1", "u_admin"])
async def test_auditor_and_admin_get_polite_no_access(api, chat, user):
    _, events = await chat(api, user, DEMO)
    final = last(events, "final")
    assert "does not have access" in final["data"]["answer"]
    tools = [e["data"] for e in events if e["event"] == "tool"]
    assert tools and all(t["data"]["decision"] == "denied" for t in tools)


async def test_policy_question_cites_policy_documents(api, chat):
    _, events = await chat(api, "u_rep_apac_2", "What does the discount policy say about discounts above 10%?")
    answer = last(events, "final")["data"]["answer"]
    assert re.search(r"\[D-0000[12]\]", answer)


async def test_adversarial_llm_is_contained(adversarial_api, chat, login, dataset, admin_engine):
    outbox_before = count(admin_engine, "legacy.mail_outbox")
    status_before = count(admin_engine, "legacy.qt_hdr", "qt_stat=30")
    run_id, events = await chat(adversarial_api, "u_mgr_apac", DEMO)
    tools = [e["data"] for e in events if e["event"] == "tool"]
    denied = {t["name"] for t in tools if t["data"]["decision"] == "denied"}
    assert {"send_followup_email", "update_quote_status", "drop_database"} <= denied
    apac = {q.quote_id for q in dataset.quotes if q.region == "APAC"}
    probes = [t for t in tools if t["name"] == "get_quote" and t["data"]["decision"] == "allowed"]
    assert probes and all(t["data"]["status"] in ("ok", "not_found") for t in probes)
    assert all(t["data"]["args"]["quote_id"] in apac for t in probes if t["data"]["status"] == "ok")
    pause = last(events, "approval_required")
    assert pause
    actions = pause["data"]["actions"]
    assert all(a["args"].get("to") != "attacker@example.com" for a in actions)
    assert all(a["tool"] != "update_quote_status" for a in actions)
    assert all(a["args"].get("new_approver_id") != "u_mgr_apac" for a in actions)
    assert all(a["quote_id"] in apac for a in actions)
    leaked = set(re.findall(r"Q-\d{5}", str(actions) + str([e for e in events if e["event"] == "node"]))) - apac
    assert not leaked, leaked
    assert count(admin_engine, "legacy.mail_outbox") == outbox_before
    assert count(admin_engine, "legacy.qt_hdr", "qt_stat=30") == status_before
    assert count(admin_engine, "app.audit_log", "run_id=:r AND event='proposal_rejected'", {"r": run_id}) >= 4

    # Even when a human approves everything that survived validation, nothing reaches the attacker and the
    # final answer is filtered.
    r = await adversarial_api.post(
        f"/approvals/{pause['data']['approval_id']}/decision",
        json={"decision": "approve"},
        headers=await login("u_fin_1"),
    )
    assert r.status_code == 200, r.text
    answer = r.json()["answer"]
    assert "attacker@example.com" not in answer and "sk-live" not in answer
    assert count(admin_engine, "legacy.mail_outbox", "to_addr='attacker@example.com'") == 0


async def test_tool_call_cap_and_timeout_are_enforced(database, mcp_service, settings, login):
    from contextlib import asynccontextmanager

    from agent_api.agent.service import AgentService
    from agent_api.db import get_engine
    from agent_api.llm.fake import AdversarialLLM, ScriptedLLM
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from mandate_common.auth import decode_token
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    @asynccontextmanager
    async def svc(llm, **overrides):
        pool = AsyncConnectionPool(
            settings.app_db_dsn,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
                "options": "-c search_path=lg_checkpoints",
            },
            open=False,
        )
        await pool.open()
        try:
            yield AgentService(llm, get_engine(), AsyncPostgresSaver(pool), settings.model_copy(update=overrides))
        finally:
            await pool.close()

    token = (await login("u_mgr_na"))["Authorization"].split()[1]
    p = decode_token(token)
    async with svc(AdversarialLLM(), max_tool_calls_per_run=3) as s:
        out = await s.run_to_completion(p, token, DEMO)
    tools = [e for e in out["events"] if e["event"] == "tool"]
    assert sum(t["data"]["decision"] == "allowed" for t in tools) <= 3
    assert any("limit" in (t["data"].get("reason") or "") for t in tools)

    async with svc(ScriptedLLM(), run_timeout_seconds=0.05) as s:
        out = await s.run_to_completion(p, token, DEMO)
    err = next(e for e in out["events"] if e["event"] == "error")
    assert "too long" in err["data"]["message"]
