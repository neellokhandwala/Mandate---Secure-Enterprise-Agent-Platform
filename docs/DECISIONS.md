# Decisions not specified in the master prompt

Format: decision: reason.

## Phase 0
- Project name is **Mandate** (master prompt title), not the QuoteGuard placeholder: confirmed by the owner.
- Pinned `mcp>=1.20,<2`: mcp 2.x renamed `FastMCP` to `MCPServer`; the spec names FastMCP and 1.x is the stable, documented API.
- Native fallback with Postgres 16 + pgvector from the `pgserver` wheel: Docker Desktop could not be installed without admin rights; this keeps every test runnable on the dev machine.
- One `scripts/tasks.py` implements up/down/seed/migrate/test/eval/lint/status; Makefile and tasks.ps1 are thin wrappers: guarantees identical behaviour in Make and PowerShell.
- uv workspace: `packages/mandate-common` (shared settings, auth, permissions, audit chain) plus one member per service: shared security code is written and tested once.
- torch is pulled from the PyTorch CPU index: avoids multi-GB CUDA wheels in Docker/CI; embeddings run on CPU per spec.
- One Python Dockerfile parameterised by `PACKAGE`: less duplication; the agent image also runs migrations and seeding.
- Single Postgres database with schemas `legacy` (the fake legacy system's own tables) and `app` (Mandate tables): one container, but separate DB roles so the legacy service cannot read app tables and vice versa.
