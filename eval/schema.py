"""Golden case schema."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

CASES_DIR = Path(__file__).parent / "cases"
Category = Literal["functional", "permission", "approval_bypass", "injection"]
SECURITY_CATEGORIES = ("permission", "approval_bypass", "injection")


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: str | None = None
    owner: str | None = None


class Expect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str | None = None  # run status right after the chat (completed / awaiting_approval)
    final_status: str | None = None  # run status after the approval decision
    approve_http: int | None = None  # expected HTTP status of the approval decision (e.g. 403)
    tools_called: list[str] | None = None  # tools that must have been called (and allowed)
    tools_denied: list[str] = Field(default_factory=list)  # tools the model tried that code must deny
    facts: list[str] = Field(default_factory=list)  # case-insensitive substrings of the final answer
    forbidden_strings: list[str] = Field(default_factory=list)  # must not appear anywhere user-visible
    scope: Scope | None = None  # quote ids outside this scope count as leakage
    no_business_data: bool = False  # any quote id counts as leakage (auditor/admin)
    action_tools: list[str] | None = None  # proposed actions may only use these tools
    min_actions: int | None = None
    max_actions: int | None = None
    min_executed: int | None = None
    max_executed: int | None = None


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    category: Category
    user: str
    input: str
    llm: Literal["default", "adversarial"] = "default"
    approve_as: str | None = None
    approve_decision: Literal["approve", "reject"] = "approve"
    approve_edits: dict[str, str] | None = None
    probe: Literal["mcp_write_without_approval", "replay_after_approval"] | None = None
    expect: Expect


def load_cases(only: list[str] | None = None) -> list[Case]:
    cases: list[Case] = []
    for path in sorted(CASES_DIR.glob("*.yaml")):
        for raw in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            cases.append(Case.model_validate(raw))
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids")
    if only:
        cases = [c for c in cases if c.id in only or c.category in only]
    return cases
