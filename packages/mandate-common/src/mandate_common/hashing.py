"""Canonical JSON and hashes used for approval binding and the audit chain."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def action_hash(tool: str, args: dict[str, Any]) -> str:
    """Binds an approval to the exact tool and arguments that were shown to the approver."""
    return sha256_hex(canonical_json({"tool": tool, "args": args}))
