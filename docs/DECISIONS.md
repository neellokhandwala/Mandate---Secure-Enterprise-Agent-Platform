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

## Phase 1
- Legacy writes require an `IDEM_KEY` and store the XML response; replays return the stored response (header `X-Idem-Replay: 1`), key reuse for a different operation returns E409: idempotency is enforced at the lowest layer too.
- Legacy login is client-credentials plus `ACT_AS` (on-behalf-of user id); writes are stamped with that user: realistic integration-account pattern without a shared anonymous super-user. The legacy system does NOT enforce row-level access; the MCP server does (documented gap).
- Legacy application errors are HTTP 200 with `<RC>E4xx</RC>`: a deliberate legacy quirk the MCP adapter must handle.
- Page size is capped at 50 and the only filter is `QT_STAT`: forces the MCP server to paginate and filter.
- Dates are offsets from the seed run time (deterministic per seed): keeps "pending more than five days" meaningful whenever data is seeded.
- Exactly 72 target quotes (18/region, 12 per delay reason); non-target pending quotes are either <= $50k or pending <= 5 days: makes the expected answer set exact for tests and eval.
- Every seeded user shares DEMO_PASSWORD from .env, hashed with stdlib scrypt: demo only, no extra native dependency.
- Tests use a separate `mandate_test` database and re-seed once per session: tests never clobber dev data.
- ruff line length 120 with E501 delegated to the formatter: long SQL literals stay readable.
