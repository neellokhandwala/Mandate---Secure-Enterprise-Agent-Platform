# Mandate progress

Status legend: [x] done and verified, [ ] not done. Each phase lists the verification commands that were actually run.

## Environment notes
- Dev machine: Windows, Python 3.12.10, Node 24, uv 0.14 (via `python -m uv`).
- Docker Desktop could not be installed (installer requires administrator elevation, which this account lacks; no WSL).
  Everything is therefore verified natively: Postgres 16 + pgvector from the `pgserver` wheel (`scripts/devdb.py`),
  services as local processes (`scripts/tasks.py`, forced with `MANDATE_NATIVE=1` or automatic when docker is absent).
  `docker-compose.yml`, Dockerfiles and the CI compose job are written but **not executed locally**.

## Phases
- [ ] Phase 0: Scaffold
- [ ] Phase 1: Legacy system and data
- [ ] Phase 2: Auth and RBAC
- [ ] Phase 3: MCP server
- [ ] Phase 4: Permission-aware RAG
- [ ] Phase 5: Agent and approvals
- [ ] Phase 6: Audit, tracing, cost
- [ ] Phase 7: Web UI
- [ ] Phase 8: Evaluation and CI gate
- [ ] Phase 9: Docs and demo
- [ ] Phase 10 (optional stretch): skipped unless everything else is green
