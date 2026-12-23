"""Redaction for audit arguments and agent output."""

from __future__ import annotations

import re
from typing import Any

from mandate_common.hashing import sha256_hex

SECRET_KEYS = re.compile(r"(pass(word)?|secret|token|authorization|api[_-]?key|credential|cookie)", re.I)
SECRET_VALUES = [
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),  # JWT
    re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_-]{16,}\b"),  # provider API keys
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}", re.I),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # cloud access key ids
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
LONG_TEXT_KEYS = {"body", "note", "text", "content"}
MAX_AUDIT_TEXT = 200
REDACTED = "[REDACTED]"


def redact_secrets(text: str) -> str:
    for pat in SECRET_VALUES:
        text = pat.sub(REDACTED, text)
    return text


def redact_emails(text: str, allowed: set[str]) -> str:
    allowed_lower = {a.lower() for a in allowed}
    return EMAIL_RE.sub(lambda m: m.group(0) if m.group(0).lower() in allowed_lower else "[REDACTED EMAIL]", text)


def filter_output(text: str, allowed_emails: set[str]) -> str:
    """Final output filter: no secrets, and no email addresses outside the allowed recipient list."""
    return redact_emails(redact_secrets(text), allowed_emails)


def redact_args(value: Any, key: str = "") -> Any:
    """Redact tool arguments before they are written to the audit log."""
    if key and SECRET_KEYS.search(key):
        return REDACTED
    if isinstance(value, dict):
        return {k: redact_args(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_args(v, key) for v in value]
    if isinstance(value, str):
        value = redact_secrets(value)
        if key in LONG_TEXT_KEYS and len(value) > MAX_AUDIT_TEXT:
            return f"{value[:MAX_AUDIT_TEXT]}... [len={len(value)} sha256={sha256_hex(value)[:16]}]"
    return value
