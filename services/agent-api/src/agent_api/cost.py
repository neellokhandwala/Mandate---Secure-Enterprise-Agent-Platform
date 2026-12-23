"""Estimated LLM cost from config/pricing.yaml (placeholder prices the owner edits; always labelled estimates)."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import yaml
from mandate_common.settings import repo_root


@lru_cache
def load_pricing() -> dict[str, Any]:
    path = repo_root() / "config" / "pricing.yaml"
    return yaml.safe_load(path.read_text()) if path.exists() else {"models": {}, "default": {"input": 0, "output": 0}}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    pricing = load_pricing()
    p = pricing.get("models", {}).get(model) or pricing.get("default") or {"input": 0, "output": 0}
    return round((input_tokens * float(p["input"]) + output_tokens * float(p["output"])) / 1_000_000, 6)
