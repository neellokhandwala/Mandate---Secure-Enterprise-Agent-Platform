"""Phase 6: tamper-evident audit API, shared trace ids across services, per-run tokens/latency/cost."""

from __future__ import annotations

import pytest
from agent_api.cost import estimate_cost
from sqlalchemy import text

pytestmark = pytest.mark.integration


def test_cost_estimates_follow_pricing_file():
    assert estimate_cost("gpt-4o-mini", 1_000_000, 0) == pytest.approx(0.15)
    assert estimate_cost("gpt-4o-mini", 0, 1_000_000) == pytest.approx(0.60)
    assert estimate_cost("fake-scripted", 10_000, 10_000) == 0
    assert estimate_cost("some-unknown-model", 1_000_000, 1_000_000) == pytest.approx(5.0)  # default row


@pytest.mark.parametrize(
    ("user", "code"), [("u_aud_1", 200), ("u_admin", 200), ("u_fin_1", 403), ("u_mgr_na", 403), ("u_rep_na_1", 403)]
)
async def test_audit_endpoints_are_auditor_admin_only(api, login, user, code):
    assert (await api.get("/audit", headers=await login(user))).status_code == code
    assert (await api.get("/audit/verify", headers=await login(user))).status_code == code


async def test_failed_login_and_admin_changes_are_audited(api, login, admin_engine):
    await api.post("/auth/token", data={"username": "u_rep_na_1", "password": "wrong"})
    await api.patch("/admin/users/u_rep_apac_2", json={"active": True}, headers=await login("u_admin"))
    with admin_engine.connect() as conn:
        failed = conn.execute(
            text(
                "SELECT count(*) FROM app.audit_log WHERE event='login' AND decision='denied' AND actor_id='u_rep_na_1'"
            )
        ).scalar()
        changed = conn.execute(
            text("SELECT count(*) FROM app.audit_log WHERE event='user_updated' AND actor_id='u_admin'")
        ).scalar()
    assert failed >= 1 and changed >= 1


async def test_verify_detects_tampering_through_the_api(api, login, admin_engine):
    hdr = await login("u_aud_1")
    assert (await api.get("/audit/verify", headers=hdr)).json()["ok"] is True
    with admin_engine.connect() as conn:
        victim_id, original = conn.execute(
            text("SELECT id, decision FROM app.audit_log ORDER BY id DESC OFFSET 3 LIMIT 1")
        ).one()
    tampered = "allowed" if original != "allowed" else "denied"

    def set_decision(value: str) -> None:
        # Only a superuser that disables the append-only trigger can do this; the app role cannot.
        with admin_engine.begin() as conn:
            conn.execute(text("ALTER TABLE app.audit_log DISABLE TRIGGER audit_log_no_update"))
            conn.execute(text("UPDATE app.audit_log SET decision=:d WHERE id=:i"), {"d": value, "i": victim_id})
            conn.execute(text("ALTER TABLE app.audit_log ENABLE TRIGGER audit_log_no_update"))

    set_decision(tampered)
    try:
        report = (await api.get("/audit/verify", headers=hdr)).json()
        assert report["ok"] is False
        assert report["first_bad_id"] == victim_id
    finally:
        set_decision(original)
    assert (await api.get("/audit/verify", headers=hdr)).json()["ok"] is True


async def test_deleting_a_row_is_detected(admin_engine):
    from mandate_common.audit import verify_rows

    with admin_engine.connect() as conn:
        trans = conn.begin()
        try:
            conn.execute(text("ALTER TABLE app.audit_log DISABLE TRIGGER audit_log_no_update"))
            victim = conn.execute(text("SELECT id FROM app.audit_log ORDER BY id DESC OFFSET 5 LIMIT 1")).scalar()
            conn.execute(text("DELETE FROM app.audit_log WHERE id=:i"), {"i": victim})
            rows = [dict(r) for r in conn.execute(text("SELECT * FROM app.audit_log ORDER BY id")).mappings()]
            report = verify_rows(rows)
            assert not report.ok and report.first_bad_id > victim
        finally:
            trans.rollback()  # never actually remove audit history


async def test_trace_id_and_run_id_are_shared_across_services(api, chat, admin_engine, dataset):
    q = next(q for q in dataset.target_quotes() if q.region == "NA")
    run_id, _ = await chat(api, "u_mgr_na", f"What is the status of {q.quote_id}?")
    with admin_engine.connect() as conn:
        rows = conn.execute(text("SELECT source, trace_id FROM app.audit_log WHERE run_id=:r"), {"r": run_id}).all()
    by_source = {}
    for source, trace_id in rows:
        by_source.setdefault(source, set()).add(trace_id)
    assert {"agent-api", "mcp-server"} <= set(by_source)
    traces = by_source["agent-api"] | by_source["mcp-server"]
    assert None not in traces and len(traces) == 1


async def test_run_records_tokens_node_latency_and_cost(api, chat, login, admin_engine):
    run_id, _ = await chat(api, "u_fin_2", "What does the approval matrix say about quotes above $100,000?")
    detail = (await api.get(f"/runs/{run_id}", headers=await login("u_fin_2"))).json()
    run, events = detail["run"], detail["events"]
    llm = [e for e in events if e["kind"] == "llm"]
    nodes = [e for e in events if e["kind"] == "node"]
    assert run["llm_model"] == "fake-scripted" and run["prompt_version"] == "v1"
    assert run["input_tokens"] == sum(e["data"]["input_tokens"] for e in llm) > 0
    assert run["output_tokens"] == sum(e["data"]["output_tokens"] for e in llm) > 0
    assert all(e["data"]["estimated"] for e in llm)  # fake LLM token counts are labelled estimates
    assert {n["name"] for n in nodes} >= {"classify_intent", "plan", "gather_data", "summarize"}
    assert all(n["latency_ms"] is not None for n in nodes)
    assert float(run["est_cost_usd"]) == sum(
        estimate_cost(e["data"]["model"], e["data"]["input_tokens"], e["data"]["output_tokens"]) for e in llm
    )
    assert run["latency_ms"] > 0 and run["trace_id"]
