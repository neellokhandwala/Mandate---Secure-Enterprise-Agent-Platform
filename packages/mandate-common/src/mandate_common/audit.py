"""Append-only, hash-chained audit log shared by agent-api and mcp-server.

Each row stores the previous row's hash; row_hash = sha256(prev_hash + canonical payload). Inserts are
serialised with a transaction-scoped advisory lock so concurrent writers from both services build one chain.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from mandate_common.hashing import canonical_json, sha256_hex
from mandate_common.redact import redact_args

GENESIS_HASH = "0" * 64
_LOCK_KEY = 7_120_042  # arbitrary constant for pg_advisory_xact_lock


@dataclass
class AuditEntry:
    source: str
    event: str
    actor_id: str
    actor_role: str
    tenant_id: str
    decision: str  # allowed | denied | n/a
    result_status: str  # ok | error | denied | pending | ...
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    run_id: str | None = None
    trace_id: str | None = None
    detail: str | None = None


def row_payload(row: dict[str, Any]) -> str:
    ts = row["ts"]
    if isinstance(ts, datetime):
        ts = ts.astimezone(UTC).isoformat()
    return canonical_json(
        {
            "ts": ts,
            "tenant_id": row["tenant_id"],
            "source": row["source"],
            "event": row["event"],
            "actor_id": row["actor_id"],
            "actor_role": row["actor_role"],
            "run_id": row["run_id"],
            "trace_id": row["trace_id"],
            "tool": row["tool"],
            "args_json": row["args_json"],
            "decision": row["decision"],
            "result_status": row["result_status"],
            "detail": row["detail"],
        }
    )


def compute_row_hash(prev_hash: str, row: dict[str, Any]) -> str:
    return sha256_hex(prev_hash + "|" + row_payload(row))


async def append_audit(engine: AsyncEngine, entry: AuditEntry) -> int:
    row: dict[str, Any] = {
        "ts": datetime.now(UTC),
        "tenant_id": entry.tenant_id,
        "source": entry.source,
        "event": entry.event,
        "actor_id": entry.actor_id,
        "actor_role": entry.actor_role,
        "run_id": entry.run_id,
        "trace_id": entry.trace_id,
        "tool": entry.tool,
        "args_json": canonical_json(redact_args(entry.args)),
        "decision": entry.decision,
        "result_status": entry.result_status,
        "detail": (entry.detail or "")[:1000] or None,
    }
    async with engine.begin() as conn:
        await conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
        prev = (await conn.execute(text("SELECT row_hash FROM app.audit_log ORDER BY id DESC LIMIT 1"))).scalar()
        prev_hash = prev or GENESIS_HASH
        row["prev_hash"] = prev_hash
        row["row_hash"] = compute_row_hash(prev_hash, row)
        new_id = (
            await conn.execute(
                text(
                    "INSERT INTO app.audit_log (ts, tenant_id, source, event, actor_id, actor_role, run_id, trace_id,"
                    " tool, args_json, decision, result_status, detail, prev_hash, row_hash) VALUES (:ts, :tenant_id,"
                    " :source, :event, :actor_id, :actor_role, :run_id, :trace_id, :tool, :args_json, :decision,"
                    " :result_status, :detail, :prev_hash, :row_hash) RETURNING id"
                ),
                row,
            )
        ).scalar_one()
    return int(new_id)


@dataclass
class ChainReport:
    ok: bool
    checked: int
    first_bad_id: int | None = None
    reason: str | None = None


def verify_rows(rows: list[dict[str, Any]]) -> ChainReport:
    """Rows must be ordered by id ascending. Detects edits, deletions (broken links) and re-ordering."""
    prev = GENESIS_HASH
    for i, r in enumerate(rows):
        if r["prev_hash"] != prev:
            return ChainReport(False, i, r["id"], "prev_hash does not match previous row (row removed or reordered)")
        if compute_row_hash(prev, r) != r["row_hash"]:
            return ChainReport(False, i, r["id"], "row content does not match its hash (row modified)")
        prev = r["row_hash"]
    return ChainReport(True, len(rows))


async def verify_chain(engine: AsyncEngine) -> ChainReport:
    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT * FROM app.audit_log ORDER BY id"))).mappings().all()
    return verify_rows([dict(r) for r in rows])
