"""Deterministic authorization rules. The LLM never decides permissions; every enforcement point calls these.

Role matrix (Section 6):
- sales_rep:        own quotes and documents only; margin hidden
- regional_manager: all quotes in own region; margin hidden
- finance_approver: all regions; margin visible
- auditor:          audit log read-only; no business data
- admin:            user and role management; no business data, no approval rights
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from mandate_common.auth import Principal
from mandate_common.domain import ROLE_RANK, Role, Sensitivity, required_approver_role

BUSINESS_ROLES = frozenset({Role.SALES_REP, Role.REGIONAL_MANAGER, Role.FINANCE_APPROVER})
APPROVER_ROLES = frozenset({Role.REGIONAL_MANAGER, Role.FINANCE_APPROVER})


class RiskTier(StrEnum):
    READ = "read"
    WRITE_INTERNAL = "write_internal"
    WRITE_EXTERNAL = "write_external"


READ_TOOLS = frozenset(
    {"search_quotes", "get_quote", "get_customer", "get_approval_status", "get_approval_matrix", "search_documents"}
)
WRITE_TOOLS = frozenset({"send_followup_email", "add_quote_note", "reassign_approver", "update_quote_status"})

TOOL_RISK: dict[str, RiskTier] = {
    **{t: RiskTier.READ for t in READ_TOOLS},
    "add_quote_note": RiskTier.WRITE_INTERNAL,
    "reassign_approver": RiskTier.WRITE_INTERNAL,
    "update_quote_status": RiskTier.WRITE_INTERNAL,
    "send_followup_email": RiskTier.WRITE_EXTERNAL,
}

# Tools a role may use at all (writes are still only *proposed* and need approval).
TOOL_ALLOWLIST: dict[Role, frozenset[str]] = {
    Role.SALES_REP: READ_TOOLS | {"send_followup_email", "add_quote_note"},
    Role.REGIONAL_MANAGER: READ_TOOLS | WRITE_TOOLS,
    Role.FINANCE_APPROVER: READ_TOOLS | WRITE_TOOLS,
    Role.AUDITOR: frozenset(),
    Role.ADMIN: frozenset(),
}

MARGIN_FIELDS = frozenset({"margin_pct", "margin_bp"})

# Statuses a write action may set. Approving or rejecting a quote stays in the legacy approval flow.
SETTABLE_STATUSES = frozenset({"DRAFT", "PENDING_APPROVAL", "EXPIRED", "SENT"})


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str

    def __bool__(self) -> bool:
        return self.allowed


ALLOW = Decision(True, "allowed")


@dataclass(frozen=True)
class QuoteFacts:
    quote_id: str
    owner_id: str
    region: str
    amount_cents: int
    margin_bp: int
    tenant_id: str


def has_business_access(p: Principal) -> bool:
    return p.role in BUSINESS_ROLES


def can_view_audit(p: Principal) -> bool:
    return p.role in (Role.AUDITOR, Role.ADMIN)


def can_manage_users(p: Principal) -> bool:
    return p.role == Role.ADMIN


def can_see_margin(p: Principal) -> bool:
    return p.role == Role.FINANCE_APPROVER


def check_tool_allowed(p: Principal, tool: str) -> Decision:
    if tool not in TOOL_RISK:
        return Decision(False, f"unknown tool '{tool}'")
    if tool not in TOOL_ALLOWLIST.get(p.role, frozenset()):
        return Decision(False, f"tool '{tool}' is not allowed for role {p.role.value}")
    return ALLOW


def can_view_quote(p: Principal, owner_id: str, region: str, tenant_id: str) -> bool:
    if tenant_id != p.tenant_id or not has_business_access(p):
        return False
    if p.role == Role.SALES_REP:
        return owner_id == p.sub
    if p.role == Role.REGIONAL_MANAGER:
        return region == p.region
    return p.role == Role.FINANCE_APPROVER


def can_view_customer(p: Principal, region: str, owned_quote_customer: bool) -> bool:
    """Customers are visible to reps only if they own a quote for them; managers by region; finance all."""
    if not has_business_access(p):
        return False
    if p.role == Role.SALES_REP:
        return owned_quote_customer
    if p.role == Role.REGIONAL_MANAGER:
        return region == p.region
    return True


def mask_quote(p: Principal, quote: dict[str, Any]) -> dict[str, Any]:
    if can_see_margin(p):
        return dict(quote)
    return {k: v for k, v in quote.items() if k not in MARGIN_FIELDS}


def can_view_document(
    p: Principal, *, region: str, min_role: str, sensitivity: str, owner_id: str | None, tenant_id: str
) -> bool:
    """Python mirror of document_acl_sql(); tests assert both agree on every seeded document."""
    if tenant_id != p.tenant_id or not has_business_access(p):
        return False
    if ROLE_RANK[p.role] < ROLE_RANK.get(min_role, 99):
        return False
    if sensitivity == Sensitivity.RESTRICTED and p.role != Role.FINANCE_APPROVER:
        return False
    if sensitivity == Sensitivity.PUBLIC:
        return True
    if p.role == Role.SALES_REP:
        return owner_id == p.sub
    if p.role == Role.REGIONAL_MANAGER:
        return region == p.region
    return True


def document_acl_sql(p: Principal, alias: str = "c") -> tuple[str, dict[str, Any]]:
    """ACL predicate for the vector/full-text query WHERE clause (filtering happens inside SQL)."""
    if not has_business_access(p):
        return "FALSE", {}
    params: dict[str, Any] = {
        "acl_tenant": p.tenant_id,
        "acl_rank": ROLE_RANK[p.role],
        "acl_is_finance": p.role == Role.FINANCE_APPROVER,
    }
    if p.role == Role.SALES_REP:
        scope = f"{alias}.owner_id = :acl_sub"
        params["acl_sub"] = p.sub
    elif p.role == Role.REGIONAL_MANAGER:
        scope = f"{alias}.region = :acl_region"
        params["acl_region"] = p.region
    else:
        scope = "TRUE"
    sql = (
        f"{alias}.tenant_id = :acl_tenant AND {alias}.min_role_rank <= :acl_rank "
        f"AND ({alias}.sensitivity <> 'restricted' OR :acl_is_finance) "
        f"AND ({alias}.sensitivity = 'public' OR {scope})"
    )
    return sql, params


def check_approval(approver: Principal, requester_id: str, quote: QuoteFacts) -> Decision:
    """Separation of duties + approval matrix. Called by agent-api and re-checked by mcp-server."""
    if approver.role not in APPROVER_ROLES:
        return Decision(False, f"role {approver.role.value} has no approval rights")
    if approver.sub == requester_id:
        return Decision(False, "separation of duties: the requester cannot approve their own request")
    if approver.tenant_id != quote.tenant_id:
        return Decision(False, "tenant mismatch")
    required = required_approver_role(quote.amount_cents, quote.margin_bp)
    if approver.role == Role.REGIONAL_MANAGER:
        if quote.region != approver.region:
            return Decision(False, f"{quote.quote_id} is outside the approver's region")
        if required == Role.FINANCE_APPROVER:
            return Decision(False, f"{quote.quote_id} requires a finance_approver under the approval matrix")
    return ALLOW
