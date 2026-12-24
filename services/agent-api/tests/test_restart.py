"""A paused approval survives an agent-api restart (LangGraph state lives in the Postgres checkpointer)."""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).parent))
from conftest import parse_sse

pytestmark = pytest.mark.integration
PORT = 18000


def _start(service_factory, mcp_service):
    return service_factory(
        "agent-api",
        ["-m", "uvicorn", "agent_api.main:app", "--port", str(PORT), "--loop", "asyncio:SelectorEventLoop"],
        PORT,
        {"MCP_URL": mcp_service},
        service="agent-api",
    )


async def _token(client: httpx.AsyncClient, user: str, password: str) -> dict[str, str]:
    r = await client.post("/auth/token", data={"username": user, "password": password})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_restart_mid_approval_then_resume(service_factory, mcp_service, settings, dataset, admin_engine):
    pw = settings.demo_password.get_secret_value()
    base = f"http://127.0.0.1:{PORT}"
    svc = _start(service_factory, mcp_service)
    try:
        async with httpx.AsyncClient(base_url=base, timeout=300) as c:
            q = next(q for q in dataset.target_quotes() if q.region == "APAC")
            r = await c.post(
                "/chat",
                headers=await _token(c, "u_mgr_apac", pw),
                json={"message": f"Add a note to {q.quote_id} saying restart-test follow-up"},
            )
            events = parse_sse(r.text)
            pause = next(e["data"] for e in events if e["event"] == "approval_required")
            approval_id, run_id = pause["data"]["approval_id"], events[0]["data"]["run_id"]
    finally:
        svc.stop()  # hard stop while the run waits for approval

    with admin_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT status FROM app.runs WHERE run_id=:r"), {"r": run_id}).scalar()
            == "awaiting_approval"
        )
        assert (
            conn.execute(text("SELECT count(*) FROM legacy.qt_note WHERE note_txt LIKE '%restart-test%'")).scalar() == 0
        )

    svc = _start(service_factory, mcp_service)
    try:
        async with httpx.AsyncClient(base_url=base, timeout=300) as c:
            r = await c.post(
                f"/approvals/{approval_id}/decision",
                json={"decision": "approve"},
                headers=await _token(c, "u_fin_2", pw),
            )
            assert r.status_code == 200, r.text
            assert r.json()["status"] == "completed"
            assert r.json()["results"][0]["ok"]
    finally:
        svc.stop()
    with admin_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT count(*) FROM legacy.qt_note WHERE note_txt LIKE '%restart-test%'")).scalar() == 1
        )
        assert conn.execute(text("SELECT status FROM app.runs WHERE run_id=:r"), {"r": run_id}).scalar() == "completed"
