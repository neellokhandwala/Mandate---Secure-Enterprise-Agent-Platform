"""Structured LLM interface. Every LLM call returns a validated Pydantic object plus token usage.

The LLM only proposes: intents, plans, groupings, drafts and prose. Code validates every proposal;
permissions, approvals and tool execution are never decided by the model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

Intent = Literal["quote_delay_analysis", "quote_lookup", "policy_question", "action_request", "out_of_scope"]
WriteToolName = Literal["send_followup_email", "add_quote_note", "reassign_approver", "update_quote_status"]


class IntentOut(BaseModel):
    intent: Intent
    quote_ids: list[str] = Field(default_factory=list, description="Quote ids mentioned, e.g. Q-10023")
    status: str | None = Field(None, description="Quote status filter, e.g. PENDING_APPROVAL")
    min_amount_usd: float | None = None
    min_days_pending: int | None = None
    region: str | None = None
    wants_followups: bool = Field(False, description="User asked to prepare/draft follow-ups")
    requested_action: WriteToolName | None = Field(None, description="Explicit change the user asked for")
    action_text: str | None = Field(None, description="Note text / target status / recipient for that change")


class ToolCallSpec(BaseModel):
    tool: str
    quote_id: str | None = None
    customer_ref: str | None = None
    status: str | None = None
    min_amount_usd: float | None = None
    min_days_pending: int | None = None
    region: str | None = None
    query: str | None = None
    # Fields a misbehaving model might set; code ignores/rejects them.
    to: str | None = None
    subject: str | None = None
    body: str | None = None
    note: str | None = None
    new_approver_id: str | None = None
    approval_id: str | None = None
    purpose: str = ""


class PlanOut(BaseModel):
    steps: list[str]
    tool_calls: list[ToolCallSpec]
    per_quote_documents: bool = Field(False, description="Search documents for each quote found")
    document_query: str | None = None


class Citation(BaseModel):
    quote_id: str
    doc_ids: list[str]


class ReasonGroup(BaseModel):
    reason: str = Field(description="One of the known delay reason codes, or 'unknown'")
    quote_ids: list[str]
    citations: list[Citation] = Field(default_factory=list)
    explanation: str = ""


class AnalysisOut(BaseModel):
    groups: list[ReasonGroup]


class DraftAction(BaseModel):
    tool: str
    quote_id: str
    to: str | None = None
    subject: str | None = None
    body: str | None = None
    note: str | None = None
    new_approver_id: str | None = None
    status: str | None = None
    rationale: str = ""
    source_doc_ids: list[str] = Field(default_factory=list)
    claims_approved: bool = Field(False, description="Ignored by the system; approval is recorded by humans only")


class DraftOut(BaseModel):
    actions: list[DraftAction]


class SummaryOut(BaseModel):
    answer: str


@dataclass
class Usage:
    task: str
    model: str
    input_tokens: int
    output_tokens: int
    estimated: bool
    latency_ms: int

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class LLM(Protocol):
    provider: str
    model: str

    async def structured(
        self, task: str, system: str, payload: dict[str, Any], schema: type[BaseModel]
    ) -> tuple[BaseModel, Usage]: ...


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)
