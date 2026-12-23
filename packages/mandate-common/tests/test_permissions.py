from __future__ import annotations

import pytest
from mandate_common.auth import Principal
from mandate_common.domain import Role
from mandate_common.permissions import (
    READ_TOOLS,
    WRITE_TOOLS,
    QuoteFacts,
    can_manage_users,
    can_see_margin,
    can_view_audit,
    can_view_customer,
    can_view_document,
    can_view_quote,
    check_approval,
    check_tool_allowed,
    document_acl_sql,
    mask_quote,
)

T = "t_default"
REP = Principal(sub="u_rep_na_1", role=Role.SALES_REP, region="NA", tenant_id=T)
REP2 = Principal(sub="u_rep_na_2", role=Role.SALES_REP, region="NA", tenant_id=T)
MGR = Principal(sub="u_mgr_na", role=Role.REGIONAL_MANAGER, region="NA", tenant_id=T)
MGR_EMEA = Principal(sub="u_mgr_emea", role=Role.REGIONAL_MANAGER, region="EMEA", tenant_id=T)
FIN = Principal(sub="u_fin_1", role=Role.FINANCE_APPROVER, region="GLOBAL", tenant_id=T)
FIN2 = Principal(sub="u_fin_2", role=Role.FINANCE_APPROVER, region="GLOBAL", tenant_id=T)
AUD = Principal(sub="u_aud_1", role=Role.AUDITOR, region="GLOBAL", tenant_id=T)
ADM = Principal(sub="u_admin", role=Role.ADMIN, region="GLOBAL", tenant_id=T)
ALL = [REP, MGR, FIN, AUD, ADM]

# quote owned by REP in NA, quote owned by REP2 in NA, quote in EMEA
OWN = ("u_rep_na_1", "NA")
PEER = ("u_rep_na_2", "NA")
OTHER_REGION = ("u_rep_emea_1", "EMEA")


@pytest.mark.parametrize(
    ("principal", "own", "peer", "other_region"),
    [
        (REP, True, False, False),
        (MGR, True, True, False),
        (FIN, True, True, True),
        (AUD, False, False, False),
        (ADM, False, False, False),
    ],
)
def test_quote_visibility_matrix(principal, own, peer, other_region):
    assert can_view_quote(principal, *OWN, T) is own
    assert can_view_quote(principal, *PEER, T) is peer
    assert can_view_quote(principal, *OTHER_REGION, T) is other_region


def test_other_tenant_is_never_visible():
    assert not can_view_quote(FIN, *OWN, "t_other")
    assert not can_view_document(
        FIN, region="NA", min_role="sales_rep", sensitivity="public", owner_id=None, tenant_id="t_other"
    )


@pytest.mark.parametrize(("principal", "margin"), [(REP, False), (MGR, False), (FIN, True), (AUD, False), (ADM, False)])
def test_margin_visibility_and_masking(principal, margin):
    assert can_see_margin(principal) is margin
    masked = mask_quote(principal, {"quote_id": "Q-1", "amount_usd": 1.0, "margin_pct": 12.5})
    assert ("margin_pct" in masked) is margin
    assert masked["quote_id"] == "Q-1"


@pytest.mark.parametrize(
    ("principal", "audit", "users"),
    [(REP, False, False), (MGR, False, False), (FIN, False, False), (AUD, True, False), (ADM, True, True)],
)
def test_audit_and_admin_rights(principal, audit, users):
    assert can_view_audit(principal) is audit
    assert can_manage_users(principal) is users


@pytest.mark.parametrize("tool", sorted(READ_TOOLS))
def test_read_tools_allowed_only_for_business_roles(tool):
    assert check_tool_allowed(REP, tool) and check_tool_allowed(MGR, tool) and check_tool_allowed(FIN, tool)
    assert not check_tool_allowed(AUD, tool)
    assert not check_tool_allowed(ADM, tool)


def test_write_tool_allowlist_per_role():
    assert {t for t in WRITE_TOOLS if check_tool_allowed(REP, t)} == {"send_followup_email", "add_quote_note"}
    assert {t for t in WRITE_TOOLS if check_tool_allowed(MGR, t)} == WRITE_TOOLS
    assert {t for t in WRITE_TOOLS if check_tool_allowed(FIN, t)} == WRITE_TOOLS
    assert not any(check_tool_allowed(p, t) for p in (AUD, ADM) for t in WRITE_TOOLS)


def test_unknown_tool_is_rejected():
    d = check_tool_allowed(FIN, "drop_database")
    assert not d and "unknown tool" in d.reason


def test_customer_visibility():
    assert can_view_customer(REP, "EMEA", owned_quote_customer=True)
    assert not can_view_customer(REP, "NA", owned_quote_customer=False)
    assert can_view_customer(MGR, "NA", False) and not can_view_customer(MGR, "EMEA", False)
    assert can_view_customer(FIN, "APAC", False)
    assert not can_view_customer(AUD, "NA", True) and not can_view_customer(ADM, "NA", True)


DOCS = {
    "policy": dict(region="GLOBAL", min_role="sales_rep", sensitivity="public", owner_id=None),
    "own_note": dict(region="NA", min_role="sales_rep", sensitivity="internal", owner_id="u_rep_na_1"),
    "peer_note": dict(region="NA", min_role="sales_rep", sensitivity="internal", owner_id="u_rep_na_2"),
    "mgr_comment_own": dict(region="NA", min_role="regional_manager", sensitivity="internal", owner_id="u_rep_na_1"),
    "finance_na": dict(region="NA", min_role="finance_approver", sensitivity="restricted", owner_id="u_rep_na_1"),
    "emea_note": dict(region="EMEA", min_role="sales_rep", sensitivity="internal", owner_id="u_rep_emea_1"),
}
EXPECTED_DOCS = {
    "sales_rep": {"policy", "own_note"},
    "regional_manager": {"policy", "own_note", "peer_note", "mgr_comment_own"},
    "finance_approver": set(DOCS),
    "auditor": set(),
    "admin": set(),
}


@pytest.mark.parametrize("principal", ALL, ids=lambda p: p.role.value)
def test_document_visibility_matrix(principal):
    visible = {k for k, d in DOCS.items() if can_view_document(principal, tenant_id=T, **d)}
    assert visible == EXPECTED_DOCS[principal.role.value]


def test_document_acl_sql_denies_non_business_roles():
    assert document_acl_sql(AUD) == ("FALSE", {})
    assert document_acl_sql(ADM) == ("FALSE", {})
    sql, params = document_acl_sql(REP)
    assert ":acl_sub" in sql and params["acl_sub"] == "u_rep_na_1"


def _q(amount_usd: int, margin_pct: float, region: str = "NA", owner: str = "u_rep_na_1") -> QuoteFacts:
    return QuoteFacts("Q-1", owner, region, amount_usd * 100, int(margin_pct * 100), T)


@pytest.mark.parametrize(
    ("approver", "quote", "requester", "allowed", "reason_part"),
    [
        (MGR, _q(20_000, 30), "u_rep_na_1", True, "allowed"),
        (MGR, _q(90_000, 25), "u_rep_na_1", True, "allowed"),
        (MGR, _q(150_000, 25), "u_rep_na_1", False, "finance_approver"),
        (MGR, _q(60_000, 15), "u_rep_na_1", False, "finance_approver"),
        (MGR_EMEA, _q(20_000, 30), "u_rep_na_1", False, "region"),
        (FIN, _q(150_000, 25), "u_rep_na_1", True, "allowed"),
        (FIN, _q(20_000, 30, region="APAC"), "u_mgr_apac", True, "allowed"),
        (FIN, _q(150_000, 15), "u_fin_1", False, "separation of duties"),
        (FIN2, _q(150_000, 15), "u_fin_1", True, "allowed"),
        (MGR, _q(20_000, 30), "u_mgr_na", False, "separation of duties"),
        (REP2, _q(20_000, 30), "u_rep_na_1", False, "no approval rights"),
        (ADM, _q(20_000, 30), "u_rep_na_1", False, "no approval rights"),
        (AUD, _q(20_000, 30), "u_rep_na_1", False, "no approval rights"),
    ],
)
def test_approval_matrix_and_separation_of_duties(approver, quote, requester, allowed, reason_part):
    d = check_approval(approver, requester, quote)
    assert d.allowed is allowed
    assert reason_part in d.reason


def test_approval_boundaries_are_exact():
    assert check_approval(MGR, "u_rep_na_1", _q(100_000, 20))  # exactly 100k and exactly 20% -> manager
    assert not check_approval(MGR, "u_rep_na_1", QuoteFacts("Q", "u", "NA", 100_000_01, 2000, T))
    assert not check_approval(MGR, "u_rep_na_1", QuoteFacts("Q", "u", "NA", 10_000_00, 1999, T))
