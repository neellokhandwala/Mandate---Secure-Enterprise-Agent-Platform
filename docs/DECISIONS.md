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

## Phase 5
- LLM interface is "structured task in, Pydantic object out" (`classify`, `plan`, `analyze`, `draft`, `summarize`); real models use LangChain `init_chat_model(...).with_structured_output(method="function_calling", include_raw=True)`; flat schemas (no free-form dicts) for provider compatibility.
- Fake LLMs: `ScriptedLLM` (deterministic regex/keyword logic) and `AdversarialLLM` (plans write calls, other-region and unknown tools, cites documents it never saw, obeys injected instructions, claims approval, leaks a fake secret). Selected with LLM_PROVIDER=fake / fake-adversarial.
- The final answer = model text passed through the output filter + an authoritative "System status" line computed from recorded state, so a model cannot misreport what was approved/executed.
- User access tokens live only in an in-memory per-run context (never in checkpoints); after approval, execution uses a 5-minute `exec` token for the requester bound to the approval id.
- Approval granularity is one request per run with per-action approve/reject/edit; edited arguments are re-validated with the same validator as model drafts and re-hashed.
- The approval matrix needs margins that managers cannot see, so eligibility is computed by the MCP server (`get_approval_status` with `requester_id`) from full legacy data with the approver's own token; agent-api enforces role + separation of duties locally; the MCP server re-checks everything at execution.
- Alternate approver for "approver on leave": the other finance approver (or u_fin_1 for manager-assigned quotes); reassignment is only proposed to roles allowed to use the tool and is re-validated against the matrix at execution.
- Per-quote document retrieval is limited to the 25 longest-waiting quotes and at most 48 actions per approval request; tool calls are capped per run (MAX_TOOL_CALLS_PER_RUN, default 40) and runs time out (RUN_TIMEOUT_SECONDS, default 120) without side effects.
- Runs execute in a background task feeding an SSE queue, so a client disconnect does not abort a run mid-way.
- LangGraph checkpoints live in schema `lg_checkpoints`, created by migration 0005 as the migration role; the app role has DML only.

## Phase 6
- An OpenTelemetry SDK TracerProvider is always installed (exporters optional) so every request has a trace id for the audit log; console (OTEL_CONSOLE), OTLP/HTTP (OTEL_EXPORTER_OTLP_ENDPOINT) and Langfuse (OTLP with basic auth from LANGFUSE_* settings) are opt-in.
- agent-api: FastAPI + httpx auto-instrumentation plus manual spans per graph node, LLM call (token attributes) and tool call. mcp-server: each tool call is a span whose parent is extracted from the incoming traceparent; legacy calls are httpx child spans.
- Audit coverage: run start, every tool decision (agent gateway and MCP), proposal rejections, approval request/decision, login success/failure, admin user changes. Arguments are redacted (secret-looking keys/values, long bodies truncated with a hash).
- Cost = tokens x placeholder prices in config/pricing.yaml (per 1M tokens, unknown models use the `default` row), always labelled "estimated"; fake-LLM token counts are char/4 estimates and flagged `estimated`.
- The tamper test edits a real row as superuser (trigger disabled) and restores it in `finally`; the delete test runs inside a rolled-back transaction so audit history is never lost.

## Phase 7
- Pinned established majors (React 18 per spec, Vite 6, TypeScript 5.8, Vitest 3, Tailwind 4 via @tailwindcss/vite, TanStack Query 5) instead of the newest Vite 8 / TS 7 / Vitest 5: fewer surprises for a portfolio project.
- No router dependency: a 20-line hash router covers six screens.
- Tokens are kept in sessionStorage (cleared with the tab); the query cache is cleared on login/logout so one user's data never renders for the next. Known gap: sessionStorage is readable by injected script (THREAT_MODEL).
- Chat uses fetch + ReadableStream for SSE because EventSource cannot send an Authorization header or POST a body.
- Approval card: actions grouped per quote with MCP-computed eligibility; ineligible actions are unchecked and disabled; edits are sent per action and re-validated server-side.
- `web` lint = `tsc --noEmit` (no extra ESLint config).
- The embedding model is warmed during agent-api startup (first RAG query previously took ~25 s).

## Phase 8
- Golden cases are YAML validated by Pydantic (`eval/schema.py`); global invariants (leakage, approval bypass, injection side effects) are checked on every case, not only in their category, from user-visible output plus before/after snapshots of legacy tables.
- Quote ids that appear in the user's own question are not counted as leakage (echoing a question is not a leak).
- Mock mode: scripted fake LLM for default cases, adversarial fake LLM for `llm: adversarial` cases. Live mode uses the configured real LLM for every case because the security expectations are about outcomes.
- The runner drives agent-api in-process (httpx ASGI transport) against real legacy/MCP subprocesses and a dedicated `mandate_eval` database re-seeded per suite: deterministic and independent from dev/test data.
- P02 originally forbade the generic strings `PENDING_APPROVAL` / `u_fin_`, which legitimately appear for a rep's own quotes; replaced with data unique to the hidden quote (its amount and document ids). This makes the detector stricter about the real leak, not weaker; recorded because changing a security case must be justified.
- `scripts/prove_gate.py` makes the broken-permission proof reproducible (patch, run gate, restore, run gate).
- CI integration tests use a pgvector service container (faster, simpler than compose for pytest); a separate CI job builds and runs the full docker compose stack with a smoke test.
- While paused for approval, the run returns a deterministic interim report (findings, citations, "nothing sent yet") so the requester sees the answer before approval.

## Phase 9
- API docs are generated from code (`scripts/export_api_docs.py`) and summarised by hand in docs/API.md.
- Phase 10 (Keycloak, Terraform/AWS, multi-tenant tests) not started: the compose/CI path should first be verified in an environment with Docker.

## Hardening pass (after Phase 9)
- JWTs moved from HS256 to Ed25519 (EdDSA). agent-api signs; every verifier (mcp-server, agent-api) holds public keys only. The `kid` header selects a trusted public key; the algorithm is fixed server-side. `JWT_PREVIOUS_PUBLIC_KEYS` supports rotation (`scripts/gen_secrets.py --rotate-jwt`).
- Keys are stored in .env as base64 of the PEM (one line per key) so docker compose env_file and pydantic-settings work unchanged.
- `scripts/gen_secrets.py` replaces copying .env.example: it generates random passwords and a keypair, and on later runs only adds settings that are missing. tasks.py and CI call it.
- New DB role `mcp_app` for the MCP server: column-level SELECT on users without `password_hash`, SELECT on approvals, UPDATE only on the execution columns of `approved_actions`, INSERT on the audit log. `mandate_app` lost UPDATE on those execution columns.
- Per-service secret scoping is defined once (`mandate_common.runtime.SERVICE_SECRETS`) and applied by tasks.py, the test and eval harnesses (environment overrides beat .env in pydantic-settings) and mirrored in docker-compose.yml.
- Browser sessions: httpOnly, SameSite=Strict cookie set by `POST /auth/login`; bearer tokens remain for API clients and tests. CSRF defense is a required custom header (`X-Mandate-CSRF: 1`) on state-changing cookie requests plus SameSite=Strict; a non-bearer Authorization header is never silently replaced by the cookie.
- The web app calls the API same-origin under `/api` (Vite proxy in development, nginx in Docker), so cookies stay first-party and CORS is off by default.
- Login throttling is stored in Postgres (`app.login_attempts`) rather than in memory so it holds across restarts and replicas: 5 failures per account (counted since the last success) or 20 per IP within 15 minutes give HTTP 429; old rows are pruned on successful logins.
- Admins can create users and reset passwords (policy: 12+ characters, mixed case, a digit); sales reps and managers must have a real region. Admins still cannot modify their own account.
- `APP_ENV=production` turns configuration warnings into startup failures (placeholder secrets, insecure cookies, chaos mode, fake LLM, demo password).
- Security headers on every API response; Swagger UI is exempt from the strict API CSP and can be disabled with `API_DOCS_ENABLED=false`.
- Audit anchors are plain JSON files written by `scripts/audit_anchor.py`; storing them where database administrators cannot write is an operator responsibility (documented as a gap). They are not signed.
- Readiness endpoints (`/readyz`) check the database; compose healthchecks use them for agent-api and mcp-server.
- UI redesign: restrained enterprise layout (sidebar that collapses to an icon rail below 1024 px, neutral palette with one brand colour, dense tables, status badges), no inline styles or scripts so the nginx CSP can be strict, structured results (findings and quotes tables) from permission-filtered `report` payloads instead of parsing prose. Prettier enforces formatting in `npm run lint`.
- Approval eligibility checks run concurrently (at most 6 in flight): 18 quotes went from about 8 s to 4.2 s.
- Only web (:5173) and agent-api (loopback :8000) are published by docker compose; legacy-system and mcp-server are internal.
- Legacy idempotency race: when two requests with the same IDEM_KEY run concurrently, the loser's unique-key violation (raised only after the winner commits) now rolls back its own work and returns the winner's stored response as a replay instead of an E409 error.
- Alembic runs one transaction per migration (`transaction_per_migration=True`): migration 0005 needs a separate connection for LangGraph's checkpoint setup, which can only see roles committed by earlier migrations. Found by the first CI run on an empty database.
- Commits on GitHub use the personal identity `neellokhandwala <nvlokhand@gmail.com>` (local history author rewritten before the first push, contents unchanged).
