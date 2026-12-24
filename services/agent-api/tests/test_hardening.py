"""Hardening: browser sessions + CSRF, login throttling, security headers, admin user lifecycle, DB role separation."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration
CSRF = {"X-Mandate-CSRF": "1"}
STRONG = "Correct-Horse-9"


@pytest.fixture(scope="module", autouse=True)
def _remove_created_users(admin_engine):
    """Users created here must not leak into other tests (e.g. seeded-count checks)."""
    yield
    with admin_engine.begin() as conn:
        conn.execute(text("DELETE FROM app.login_attempts WHERE username LIKE 'u_t_%' OR ip LIKE '10.%'"))
        conn.execute(text("DELETE FROM app.users WHERE user_id LIKE 'u_t_%'"))


def _client(api: httpx.AsyncClient, ip: str = "127.0.0.1") -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app, client=(ip, 4321)), base_url="http://agent-api", timeout=120
    )


async def test_browser_login_sets_hardened_cookie_and_hides_token(api, demo_password):
    async with _client(api) as c:
        assert (
            await c.post("/auth/login", json={"username": "u_mgr_na", "password": demo_password})
        ).status_code == 403
        r = await c.post("/auth/login", json={"username": "u_mgr_na", "password": demo_password}, headers=CSRF)
        assert r.status_code == 200
        assert "access_token" not in r.json() and r.json()["user"]["role"] == "regional_manager"
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
        assert (await c.get("/auth/me")).json()["user_id"] == "u_mgr_na"


async def test_cookie_requests_that_change_state_need_the_csrf_header(api, demo_password):
    async with _client(api) as c:
        await c.post("/auth/login", json={"username": "u_fin_2", "password": demo_password}, headers=CSRF)
        no_csrf = await c.post("/approvals/apr_missing/decision", json={"decision": "approve"})
        assert no_csrf.status_code == 403 and "CSRF" in no_csrf.text
        with_csrf = await c.post("/approvals/apr_missing/decision", json={"decision": "approve"}, headers=CSRF)
        assert with_csrf.status_code == 404
        assert (await c.post("/auth/logout", headers=CSRF)).status_code == 204
        assert (await c.get("/auth/me")).status_code == 401


async def test_non_bearer_authorization_header_is_not_replaced_by_the_cookie(api, demo_password):
    async with _client(api) as c:
        await c.post("/auth/login", json={"username": "u_mgr_na", "password": demo_password}, headers=CSRF)
        assert (await c.get("/auth/me", headers={"Authorization": "Basic abc"})).status_code == 401


async def test_security_headers_and_readiness(api):
    r = await api.get("/readyz")
    assert r.status_code == 200 and r.json()["status"] == "ready"
    h = r.headers
    assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer" and h["cache-control"] == "no-store"
    assert "default-src 'none'" in h["content-security-policy"]
    assert (await api.get("/meta")).json()["demo_mode"] is True


async def _new_user(api, login, role="sales_rep", region="NA") -> tuple[str, str]:
    uid = f"u_t_{uuid.uuid4().hex[:8]}"
    r = await api.post(
        "/admin/users",
        headers=await login("u_admin"),
        json={
            "user_id": uid,
            "email": f"{uid}@mandate.example",
            "display_name": "Test User",
            "role": role,
            "region": region,
            "password": STRONG,
        },
    )
    assert r.status_code == 201, r.text
    return uid, STRONG


async def test_login_throttling_per_user_then_audited(api, login, admin_engine):
    uid, pw = await _new_user(api, login)
    async with _client(api, ip="10.0.0.1") as c:
        for _ in range(5):
            assert (await c.post("/auth/token", data={"username": uid, "password": "wrong"})).status_code == 401
        blocked = await c.post("/auth/token", data={"username": uid, "password": pw})
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers
    async with _client(api, ip="10.0.0.2") as other_ip:  # per-user limit applies from any address
        assert (await other_ip.post("/auth/token", data={"username": uid, "password": pw})).status_code == 429
    with admin_engine.connect() as conn:
        throttled = conn.execute(
            text("SELECT count(*) FROM app.audit_log WHERE event='login' AND actor_id=:u AND detail LIKE 'throttled%'"),
            {"u": uid},
        ).scalar()
    assert throttled == 2


async def test_login_throttling_per_ip(api, settings, monkeypatch):
    import agent_api.routers_auth as ra

    monkeypatch.setattr(ra, "get_settings", lambda: settings.model_copy(update={"login_max_failures_per_ip": 3}))
    async with _client(api, ip="10.9.9.9") as c:
        for n in range(3):
            assert (await c.post("/auth/token", data={"username": f"nobody{n}", "password": "x"})).status_code == 401
        assert (await c.post("/auth/token", data={"username": "nobody9", "password": "x"})).status_code == 429


async def test_successful_login_resets_the_user_failure_count(api, login):
    uid, pw = await _new_user(api, login)
    async with _client(api, ip="10.0.1.1") as c:
        for _ in range(4):
            await c.post("/auth/token", data={"username": uid, "password": "wrong"})
        assert (await c.post("/auth/token", data={"username": uid, "password": pw})).status_code == 200
        for _ in range(4):
            await c.post("/auth/token", data={"username": uid, "password": "wrong"})
        assert (await c.post("/auth/token", data={"username": uid, "password": pw})).status_code == 200


async def test_admin_user_lifecycle(api, login):
    admin = await login("u_admin")
    base = {"display_name": "New Rep", "role": "sales_rep", "region": "EMEA"}
    weak = await api.post(
        "/admin/users",
        headers=admin,
        json={**base, "user_id": "u_t_weak", "email": "weak@mandate.example", "password": "short"},
    )
    assert weak.status_code == 422
    bad_region = await api.post(
        "/admin/users",
        headers=admin,
        json={**base, "region": "GLOBAL", "user_id": "u_t_region", "email": "r@mandate.example", "password": STRONG},
    )
    assert bad_region.status_code == 422
    uid, pw = await _new_user(api, login, region="EMEA")
    dup = await api.post(
        "/admin/users", headers=admin, json={**base, "user_id": uid, "email": "x@mandate.example", "password": STRONG}
    )
    assert dup.status_code == 409
    assert (await api.post("/auth/token", data={"username": uid, "password": pw})).status_code == 200
    new_pw = "Another-Secret-42"
    assert (await api.post(f"/admin/users/{uid}/password", headers=admin, json={"password": new_pw})).status_code == 204
    assert (await api.post("/auth/token", data={"username": uid, "password": pw})).status_code == 401
    assert (await api.post("/auth/token", data={"username": uid, "password": new_pw})).status_code == 200
    not_admin = await api.post(
        "/admin/users",
        headers=await login("u_fin_1"),
        json={**base, "user_id": "u_t_x", "email": "y@mandate.example", "password": STRONG},
    )
    assert not_admin.status_code == 403


async def test_mcp_db_role_is_least_privilege(database, settings):
    eng = create_engine(settings.mcp_db_url)
    try:
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(email) FROM app.users")).scalar() > 0
        for stmt in (
            "SELECT password_hash FROM app.users LIMIT 1",
            "INSERT INTO app.approval_requests (approval_id, run_id, tenant_id, requester_id, requester_role, "
            "requester_region, actions) VALUES ('x','x','t','u','r','NA','[]')",
            "UPDATE app.approval_requests SET status='approved'",
            "UPDATE app.approved_actions SET approver_id='u_fin_1'",
            "SELECT * FROM app.documents LIMIT 1",
            "UPDATE app.audit_log SET detail='x'",
        ):
            with pytest.raises(DBAPIError), eng.begin() as conn:
                conn.execute(text(stmt))
        with eng.begin() as conn:  # the one write it needs
            conn.execute(text("UPDATE app.approved_actions SET result_status=result_status WHERE false"))
    finally:
        eng.dispose()


async def test_app_role_cannot_mark_actions_executed(database, settings):
    eng = create_engine(settings.app_db_url)
    try:
        with pytest.raises(DBAPIError), eng.begin() as conn:
            conn.execute(text("UPDATE app.approved_actions SET executed_at=now() WHERE false"))
    finally:
        eng.dispose()


async def test_chat_events_carry_structured_permission_filtered_results(api, chat, dataset):
    demo = (
        "Find all pending quotes above $50,000 that have been waiting for approval for more than five days. "
        "Why are they delayed? Prepare follow-ups."
    )
    _, events = await chat(api, "u_rep_emea_1", demo)
    pause = next(e["data"]["data"] for e in events if e["event"] == "approval_required")
    own = {q.quote_id for q in dataset.target_quotes() if q.owner_id == "u_rep_emea_1"}
    assert pause["total_matches"] == len(own)
    assert {q["quote_id"] for q in pause["quotes"]} == own
    assert all("margin_pct" not in q for q in pause["quotes"])
    assert pause["findings"] and all(set(f["quote_ids"]) <= own for f in pause["findings"])
