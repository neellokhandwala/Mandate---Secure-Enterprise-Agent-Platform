"""Trace-id helper shared by services (OpenTelemetry if active, else W3C traceparent header)."""

from __future__ import annotations

import re

from opentelemetry import trace

_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


def current_trace_id(traceparent: str | None = None) -> str | None:
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        return format(ctx.trace_id, "032x")
    if traceparent:
        m = _TRACEPARENT.match(traceparent.strip())
        if m:
            return m.group(1)
    return None
