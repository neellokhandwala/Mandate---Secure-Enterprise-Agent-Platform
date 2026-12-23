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
- [ ] Phase 3: MCP server
- [ ] Phase 4: Permission-aware RAG
- [ ] Phase 5: Agent and approvals
- [ ] Phase 6: Audit, tracing, cost
- [ ] Phase 7: Web UI
- [ ] Phase 8: Evaluation and CI gate
- [ ] Phase 9: Docs and demo
- [ ] Phase 10 (optional stretch): skipped unless everything else is green
