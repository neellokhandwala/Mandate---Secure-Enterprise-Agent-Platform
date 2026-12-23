from __future__ import annotations

from datetime import timedelta

import pytest
from mandate_common.auth import Principal, decode_token, issue_token
from mandate_common.domain import Role

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("user_id", "role", "region"),
    [
        ("u_rep_na_1", "sales_rep", "NA"),
        ("u_mgr_emea", "regional_manager", "EMEA"),
        ("u_fin_1", "finance_approver", "GLOBAL"),
        ("u_aud_1", "auditor", "GLOBAL"),
        ("u_admin", "admin", "GLOBAL"),
    ],
)
async def test_login_issues_token_with_role_region_tenant(api, demo_password, user_id, role, region, settings):
    r = await api.post("/auth/token", data={"username": user_id, "password": demo_password})
    assert r.status_code == 200
    p = decode_token(r.json()["access_token"])
    assert (p.sub, p.role.value, p.region, p.tenant_id) == (user_id, role, region, settings.tenant_id)
    me = await api.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.json()["role"] == role


async def test_bad_credentials_give_identical_errors(api, demo_password):
    wrong_pw = await api.post("/auth/token", data={"username": "u_rep_na_1", "password": "nope"})
    no_user = await api.post("/auth/token", data={"username": "u_nobody", "password": demo_password})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


async def test_login_by_email_works(api, demo_password, dataset):
    u = dataset.user("u_mgr_na")
    r = await api.post("/auth/token", data={"username": u.email, "password": demo_password})
    assert r.status_code == 200


@pytest.mark.parametrize("header", [None, "Bearer garbage", "Basic abc"])
async def test_protected_endpoint_rejects_missing_or_bad_tokens(api, header):
    headers = {"Authorization": header} if header else {}
    assert (await api.get("/auth/me", headers=headers)).status_code == 401


async def test_expired_and_execution_tokens_rejected_by_api(api, settings):
    p = Principal(sub="u_mgr_na", role=Role.REGIONAL_MANAGER, region="NA", tenant_id=settings.tenant_id)
    expired = issue_token(p, ttl=timedelta(seconds=-5))
    assert (await api.get("/auth/me", headers={"Authorization": f"Bearer {expired}"})).status_code == 401
    exec_tok = issue_token(p.model_copy(update={"typ": "exec", "apr": "apr_x"}))
    assert (await api.get("/auth/me", headers={"Authorization": f"Bearer {exec_tok}"})).status_code == 401


async def test_forged_role_claim_rejected_even_with_valid_signature(api, settings):
    # A correctly signed token whose role no longer matches the database is refused.
    p = Principal(sub="u_rep_na_1", role=Role.FINANCE_APPROVER, region="NA", tenant_id=settings.tenant_id)
    tok = issue_token(p)
    assert (await api.get("/auth/me", headers={"Authorization": f"Bearer {tok}"})).status_code == 401


@pytest.mark.parametrize("user_id", ["u_rep_na_1", "u_mgr_na", "u_fin_1", "u_aud_1"])
async def test_only_admin_can_manage_users(api, login, user_id):
    assert (await api.get("/admin/users", headers=await login(user_id))).status_code == 403
    r = await api.patch("/admin/users/u_rep_na_2", json={"active": False}, headers=await login(user_id))
    assert r.status_code == 403


async def test_admin_lists_users_without_password_hashes(api, login):
    r = await api.get("/admin/users", headers=await login("u_admin"))
    assert r.status_code == 200
    assert len(r.json()) == 16
    assert all("password_hash" not in u for u in r.json())


async def test_admin_cannot_change_own_account(api, login):
    r = await api.patch("/admin/users/u_admin", json={"role": "finance_approver"}, headers=await login("u_admin"))
    assert r.status_code == 400


async def test_deactivation_and_role_change_revoke_existing_tokens(api, login, demo_password):
    target = await api.post("/auth/token", data={"username": "u_rep_latam_2", "password": demo_password})
    headers = {"Authorization": f"Bearer {target.json()['access_token']}"}
    admin = await login("u_admin")
    assert (await api.get("/auth/me", headers=headers)).status_code == 200

    assert (await api.patch("/admin/users/u_rep_latam_2", json={"active": False}, headers=admin)).status_code == 200
    assert (await api.get("/auth/me", headers=headers)).status_code == 401
    relogin = await api.post("/auth/token", data={"username": "u_rep_latam_2", "password": demo_password})
    assert relogin.status_code == 401

    await api.patch("/admin/users/u_rep_latam_2", json={"active": True}, headers=admin)
    assert (await api.get("/auth/me", headers=headers)).status_code == 200
    await api.patch("/admin/users/u_rep_latam_2", json={"role": "regional_manager"}, headers=admin)
    assert (await api.get("/auth/me", headers=headers)).status_code == 401
    await api.patch("/admin/users/u_rep_latam_2", json={"role": "sales_rep"}, headers=admin)
    assert (await api.get("/auth/me", headers=headers)).status_code == 200


async def test_admin_rejects_unknown_region(api, login):
    r = await api.patch("/admin/users/u_rep_na_2", json={"region": "MARS"}, headers=await login("u_admin"))
    assert r.status_code == 422
