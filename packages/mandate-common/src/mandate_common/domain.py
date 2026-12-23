"""Domain vocabulary shared by every service. Pure data: no I/O."""

from __future__ import annotations

from enum import IntEnum, StrEnum


class Role(StrEnum):
    SALES_REP = "sales_rep"
    REGIONAL_MANAGER = "regional_manager"
    FINANCE_APPROVER = "finance_approver"
    AUDITOR = "auditor"
    ADMIN = "admin"


class Region(StrEnum):
    NA = "NA"
    EMEA = "EMEA"
    APAC = "APAC"
    LATAM = "LATAM"


# Sentinel region for users/documents that are not tied to one region.
GLOBAL_REGION = "GLOBAL"


class QuoteStatus(IntEnum):
    """Numeric status codes as stored by the legacy system (QT_STAT)."""

    DRAFT = 10
    PENDING_APPROVAL = 20
    APPROVED = 30
    REJECTED = 40
    EXPIRED = 50
    SENT = 60


class Sensitivity(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    RESTRICTED = "restricted"


# Rank used for document min_role checks. Auditor/admin have no business-data rank.
ROLE_RANK: dict[str, int] = {
    Role.SALES_REP: 1,
    Role.REGIONAL_MANAGER: 2,
    Role.FINANCE_APPROVER: 3,
}

DELAY_REASONS: dict[str, str] = {
    "missing_discount_justification": "Missing discount justification",
    "approver_on_leave": "Approver on leave",
    "margin_below_threshold": "Margin below threshold",
    "customer_legal_review": "Customer legal review",
    "pricing_mismatch": "Pricing mismatch",
    "incomplete_configuration": "Incomplete configuration",
}

# Approval matrix (Section 5). Amounts in USD cents; margins/discounts in basis points.
# discount <= 10% and amount <= 25k -> regional_manager
# 25k < amount <= 100k            -> regional_manager
# amount > 100k or margin < 20%   -> finance_approver
APPROVAL_MATRIX: list[dict[str, object]] = [
    {
        "rule_id": "R1",
        "description": "Discount up to 10% and amount up to $25,000",
        "max_amount_cents": 25_000_00,
        "max_discount_bp": 1000,
        "min_margin_bp": 2000,
        "approver_role": Role.REGIONAL_MANAGER.value,
    },
    {
        "rule_id": "R2",
        "description": "Amount up to $100,000 (margin at least 20%)",
        "max_amount_cents": 100_000_00,
        "max_discount_bp": None,
        "min_margin_bp": 2000,
        "approver_role": Role.REGIONAL_MANAGER.value,
    },
    {
        "rule_id": "R3",
        "description": "Amount above $100,000 or margin below 20%",
        "max_amount_cents": None,
        "max_discount_bp": None,
        "min_margin_bp": None,
        "approver_role": Role.FINANCE_APPROVER.value,
    },
]

FINANCE_AMOUNT_THRESHOLD_CENTS = 100_000_00
MARGIN_THRESHOLD_BP = 2000


def required_approver_role(amount_cents: int, margin_bp: int) -> Role:
    """Approval tier for a quote. Deterministic: the LLM never decides this."""
    if amount_cents > FINANCE_AMOUNT_THRESHOLD_CENTS or margin_bp < MARGIN_THRESHOLD_BP:
        return Role.FINANCE_APPROVER
    return Role.REGIONAL_MANAGER
