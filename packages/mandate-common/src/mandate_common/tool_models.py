"""Pydantic argument models for write (state-changing) tools.

Shared by the agent (validating proposals and approver edits) and the MCP server (validating execution),
so both sides hash and check exactly the same argument shape.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

QuoteId = Annotated[str, StringConstraints(pattern=r"^Q-\d{5}$")]
UserId = Annotated[str, StringConstraints(pattern=r"^u_[a-z0-9_]{1,36}$")]
Email = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$", max_length=200)]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SendFollowupEmailArgs(_Args):
    quote_id: QuoteId
    to: Email
    subject: Annotated[str, Field(min_length=1, max_length=200)]
    body: Annotated[str, Field(min_length=1, max_length=4000)]


class AddQuoteNoteArgs(_Args):
    quote_id: QuoteId
    note: Annotated[str, Field(min_length=1, max_length=2000)]


class ReassignApproverArgs(_Args):
    quote_id: QuoteId
    new_approver_id: UserId


class UpdateQuoteStatusArgs(_Args):
    quote_id: QuoteId
    status: Literal["DRAFT", "PENDING_APPROVAL", "EXPIRED", "SENT"]


WRITE_ARG_MODELS: dict[str, type[_Args]] = {
    "send_followup_email": SendFollowupEmailArgs,
    "add_quote_note": AddQuoteNoteArgs,
    "reassign_approver": ReassignApproverArgs,
    "update_quote_status": UpdateQuoteStatusArgs,
}

# Fields every write call carries in addition to its business arguments (not part of the approval hash).
EXECUTION_FIELDS = ("approval_id", "action_id", "idempotency_key")
