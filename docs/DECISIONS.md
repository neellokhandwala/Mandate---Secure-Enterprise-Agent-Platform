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

## Phase 2
- HS256 JWT with a shared secret (>= 32 chars enforced) between agent-api (issuer) and mcp-server (verifier): simplest secure option for a single-host demo; Keycloak/OIDC is the optional Phase 10.
- Every API request re-reads the user row: deactivation or role/region change revokes existing tokens immediately.
- Token type claim `typ`: `access` (user sessions) vs `exec` (short-lived, bound to one approval, valid only at the MCP server).
- Login accepts user id or email and returns the same error for unknown user and wrong password, verifying a dummy hash for timing parity.
- Admins cannot modify their own account; app DB role gets column-level UPDATE only on (role, region, active).
- Auditor and admin can both read the audit log (spec: "audit viewer (auditor/admin only)"); neither gets business data.
- Finance approvers may approve manager-tier quotes (higher authority); managers may approve only their own region and only manager-tier quotes.
- The spec's matrix does not give discounts above 10% their own tier, so they fall under the amount/margin tiers; recorded here rather than inventing a rule.
- `update_quote_status` may only set DRAFT, PENDING_APPROVAL, EXPIRED or SENT: approving/rejecting a quote stays in the legacy approval flow, so the agent cannot approve deals.
- Sales reps may propose `send_followup_email` and `add_quote_note` only; `reassign_approver` and `update_quote_status` are manager/finance tools.
- Uvicorn runs with `--loop asyncio:SelectorEventLoop`: psycopg async does not support the Windows Proactor loop.

## Phase 3
- MCP runs stateless streamable HTTP with JSON responses and FastMCP's bearer-token middleware (custom JWT verifier); DNS-rebinding protection with an explicit allowed-hosts list.
- Uniform tool envelope `{"ok": true, "data": ...}` / `{"ok": false, "error": {code, message}}`; unexpected exceptions become `internal_error (trace <id>)`.
- "Not visible" and "does not exist" return the identical `not_found` message; the audit log records which one it was (decision=denied).
- Write tools need an `exec` token (typ=exec, apr=<approval_id>) minted by agent-api after approval, plus a matching `app.approved_actions` row whose `args_hash` equals sha256(canonical tool+args). The MCP server re-checks separation of duties and the approval matrix against live legacy data, and the email recipient allow-list (quote's customer contact + active internal business users).
- Idempotency is layered: MCP returns the stored result when the approved action already executed; the legacy system dedups by IDEM_KEY (covers concurrent calls).
- Audit chain uses a transaction-scoped advisory lock so agent-api and mcp-server append to one chain; triggers block UPDATE/DELETE/TRUNCATE for every role, in addition to grants.
- Assigned approver (id/name/role) is visible to anyone who can see the quote; only finance gets the computed `required_approver_role`. Known gap: an assigned finance approver on a quote <= $100k implies margin < 20% (THREAT_MODEL).
- Legacy client: one session per on-behalf-of user, refreshed 30 s before expiry and once after an HTTP-200 E401; retries 502/503/504, timeouts and transport errors with exponential backoff + jitter (default 4 attempts, 5 s timeout); XML parsed with defusedxml.

## Phase 4
- ACL columns (tenant, region, min_role + rank, sensitivity, owner, quote) are copied onto each chunk and the same `document_acl_sql` predicate is applied inside the vector CTE, the full-text CTE and the final select.
- Exact KNN (no HNSW/IVF index): ~600 chunks make a sequential scan fast, and approximate indexes with restrictive WHERE filters can silently return fewer than k permitted rows. At scale: HNSW with pgvector iterative scans.
- Hybrid ranking with reciprocal rank fusion (k=60) of vector rank and `ts_rank_cd` over an OR-tsquery built from sanitised alphanumeric words.
- bge query prefix ("Represent this sentence for searching relevant passages: ") for queries, none for passages; vectors normalised, cosine distance.
- Token counts are approximated as 1.3 x words (chunk budget ~400, max 500, ~40 overlap); exact tokenizer counts are unnecessary for these short documents.
- `app.embedding_cache` keyed by (sha256(text), model) so re-seeding does not re-embed unchanged text.
- Ingestion runs as the migration/seed role; the app role has SELECT only on chunks.
