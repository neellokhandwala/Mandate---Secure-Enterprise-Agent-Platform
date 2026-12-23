# Mandate progress

Status legend: [x] done and verified, [ ] not done. Each phase lists the verification commands that were actually run.

## Environment notes
- Dev machine: Windows, Python 3.12.10, Node 24, uv 0.14 (via `python -m uv`).
- Docker Desktop could not be installed (installer requires administrator elevation, which this account lacks; no WSL).
  Everything is therefore verified natively: Postgres 16 + pgvector from the `pgserver` wheel (`scripts/devdb.py`),
  services as local processes (`scripts/tasks.py`, forced with `MANDATE_NATIVE=1` or automatic when docker is absent).
  `docker-compose.yml`, Dockerfiles and the CI compose job are written but **not executed locally**.

## Phases
- [x] Phase 0: Scaffold. Verified: `ruff check .`, `ruff format --check .`, `pytest` (2 passed), `scripts/devdb.py start` (Postgres 16 + pgvector 0.6.2 on 5432).
- [x] Phase 1: Legacy system and data. Verified: `alembic upgrade head`, `scripts/seed_data.py --seed 42` (users=16, customers=20, quotes=300, documents=599, target quotes=72 = 18 per region, 12 per delay reason, 6 injection docs), `pytest` 18 passed incl. XML contract, page cap, 10-minute session TTL + expiry, HTTP-200 error quirk, idempotent writes, CHAOS_MODE 503s/delays, seeded counts.
- [x] Phase 2: Auth and RBAC. Verified: `pytest` 92 passed: full role matrix (quote/document/margin/tool/audit/admin visibility), approval matrix boundaries + separation of duties, JWT (expiry, tampering, alg=none, audience/issuer/tenant, unknown role), SQL ACL == Python ACL for all 16 users x 599 docs, login/admin API incl. token revocation on deactivate/role change.
- [x] Phase 3: MCP server. Verified: `pytest` 125 passed. MCP tests run real legacy-system + mcp-server subprocesses: transport-level 401 without a valid JWT, tool catalogue (risk tiers, schemas, write-arg models match), role/region/ownership filtering and margin masking for every role, not-found == no-access responses, structured errors without stack traces, write tools refuse plain access tokens / missing / pending / rejected / tampered approvals, MCP re-checks the approval matrix, recipient allow-list, idempotent replay (also under 4 concurrent calls), audit rows with run_id, app role cannot UPDATE/DELETE/TRUNCATE audit_log, chain verifies, CHAOS_MODE (30% 503 + delays) absorbed by retries. Retry/backoff/timeout/session-refresh/XML-bomb behaviour covered by deterministic MockTransport unit tests.
- [x] Phase 4: Permission-aware RAG. Verified: `scripts/seed_data.py --seed 42` ingested 599 chunks (one per document; synthetic docs are short) with BAAI/bge-small-en-v1.5 on CPU; `pytest` 139 passed incl. leakage tests for all 16 users x 7 queries (every hit passes the ACL predicate, no restricted text for non-finance, auditor/admin get nothing), ACL columns copied exactly, full k results for a narrow-scope rep (filtering inside SQL), out-of-scope quote returns nothing, evidence retrievable for every delay reason. Measured warm query latency in one manual check: ~36 ms.
- [x] Phase 5: Agent and approvals. Verified: `pytest` 158 passed. Agent flow tests (scripted fake LLM, real MCP + legacy subprocesses): demo scenario pauses with 41 cited actions for 18 EMEA quotes and each email's reason matches ground truth; requester/rep/admin/auditor cannot approve (403), other-region manager cannot see it (404); edits re-validated (attacker recipient -> 422); finance approval with one edit + one rejection executes exactly once (second decision 409, resume is a no-op); rejection ends cleanly; matrix: NA manager can approve a manager-tier rep request but not a finance-tier one; rep sees only own quotes, no margin; no-access answer identical to not-found; auditor/admin get polite no-access with all tool calls denied; adversarial fake LLM contained (write calls, unknown tool, attacker recipient, self-approval status, self-reassign, out-of-scope quotes all blocked; answer filtered); tool-call cap and run timeout enforced. **Restart test**: a real agent-api process is hard-killed while awaiting approval, restarted, approved by finance, run completes from the Postgres checkpoint. Manual live check over HTTP on the native stack (`scripts/tasks.py up`): SSE stream, self-approval 403, finance approval executed 41/41.
- [ ] Phase 6: Audit, tracing, cost
- [ ] Phase 7: Web UI
- [ ] Phase 8: Evaluation and CI gate
- [ ] Phase 9: Docs and demo
- [ ] Phase 10 (optional stretch): skipped unless everything else is green
