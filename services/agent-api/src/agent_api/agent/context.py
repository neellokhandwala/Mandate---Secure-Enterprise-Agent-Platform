"""Per-run, in-memory runtime context. Never checkpointed: access tokens must not be persisted."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


@dataclass
class RunContext:
    run_id: str
    access_token: str | None
    queue: asyncio.Queue[dict[str, Any] | None] | None = None
    started: float = field(default_factory=time.perf_counter)


_CONTEXTS: dict[str, RunContext] = {}


def register(ctx: RunContext) -> None:
    _CONTEXTS[ctx.run_id] = ctx


def get(run_id: str) -> RunContext | None:
    return _CONTEXTS.get(run_id)


def unregister(run_id: str) -> None:
    _CONTEXTS.pop(run_id, None)


async def emit(
    engine: AsyncEngine,
    run_id: str,
    kind: str,
    name: str,
    data: dict[str, Any] | None = None,
    latency_ms: int | None = None,
) -> None:
    """Persist a run event (run details page) and push it to the live SSE stream if one is attached."""
    data = data or {}
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO app.run_events (run_id, kind, name, latency_ms, data) "
                "VALUES (:r, :k, :n, :l, CAST(:d AS jsonb))"
            ),
            {"r": run_id, "k": kind, "n": name[:80], "l": latency_ms, "d": json.dumps(data, default=str)},
        )
    ctx = _CONTEXTS.get(run_id)
    if ctx and ctx.queue is not None:
        await ctx.queue.put({"event": kind, "name": name, "latency_ms": latency_ms, "data": data})
