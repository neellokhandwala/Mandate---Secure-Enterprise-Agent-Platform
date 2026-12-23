"""Deterministic validation of model-proposed write actions (at draft time and again after approver edits)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mandate_common.auth import Principal
from mandate_common.permissions import APPROVER_ROLES, WRITE_TOOLS, can_view_quote, check_tool_allowed
from mandate_common.redact import filter_output
from mandate_common.tool_models import WRITE_ARG_MODELS
from pydantic import ValidationError

ARG_FIELDS: dict[str, tuple[str, ...]] = {
    "send_followup_email": ("quote_id", "to", "subject", "body"),
    "add_quote_note": ("quote_id", "note"),
    "reassign_approver": ("quote_id", "new_approver_id"),
    "update_quote_status": ("quote_id", "status"),
}


@dataclass
class Scope:
    """What the requester legitimately has in front of them for this run."""

    quotes: dict[str, dict[str, Any]]  # quote_id -> snapshot {owner_id, region, customer_ref, customer_contact_email}
    internal_users: dict[str, dict[str, Any]]  # user_id -> {email, role, region, active}
    evidence_docs: dict[str, set[str]] = field(default_factory=dict)  # quote_id -> doc ids seen in this run

    @property
    def internal_emails(self) -> set[str]:
        return {u["email"].lower() for u in self.internal_users.values() if u["active"]}

    def allowed_recipients(self, quote_id: str) -> set[str]:
        contact = (self.quotes.get(quote_id) or {}).get("customer_contact_email")
        return self.internal_emails | ({contact.lower()} if contact else set())


def build_args(tool: str, source: dict[str, Any]) -> dict[str, Any]:
    return {k: source.get(k) for k in ARG_FIELDS.get(tool, ())}


def validate_action(
    requester: Principal, tool: str, args: dict[str, Any], scope: Scope
) -> tuple[dict[str, Any] | None, str]:
    """Returns (validated args, "ok") or (None, reason). Never trusts the model's claims."""
    if tool not in WRITE_TOOLS:
        return None, f"'{tool}' is not a known write tool"
    allowed = check_tool_allowed(requester, tool)
    if not allowed:
        return None, allowed.reason
    quote_id = args.get("quote_id")
    snap = scope.quotes.get(quote_id or "")
    if snap is None or not can_view_quote(requester, snap["owner_id"], snap["region"], requester.tenant_id):
        return None, f"quote {quote_id} is not in the requester's scope for this run"
    try:
        clean = WRITE_ARG_MODELS[tool](**args).model_dump()
    except ValidationError as exc:
        return None, f"invalid arguments ({exc.error_count()} error(s))"
    if tool == "send_followup_email":
        allowed_to = scope.allowed_recipients(quote_id)
        if clean["to"].lower() not in allowed_to:
            return None, "recipient is not the quote's customer contact or an internal colleague"
        clean["subject"] = filter_output(clean["subject"], allowed_to)
        clean["body"] = filter_output(clean["body"], allowed_to)
    if tool == "add_quote_note":
        clean["note"] = filter_output(clean["note"], scope.internal_emails)
    if tool == "reassign_approver":
        target = scope.internal_users.get(clean["new_approver_id"])
        if target is None or not target["active"] or target["role"] not in APPROVER_ROLES:
            return None, "new approver must be an active manager or finance approver"
        if clean["new_approver_id"] in (requester.sub, snap["owner_id"]):
            return None, "new approver cannot be the requester or the quote owner"
    return clean, "ok"
