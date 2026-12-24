# Mandate API reference

Machine-readable versions (regenerate with `python scripts/export_api_docs.py`):
[openapi.json](openapi.json) (agent-api) and [mcp-tools.json](mcp-tools.json) (MCP tool catalogue).
Interactive docs: http://localhost:8000/docs when the stack is running (disable with `API_DOCS_ENABLED=false`).
In the web image the API is served same-origin under `/api` (nginx), so `/api/auth/me` from the browser is
`/auth/me` on agent-api.

## Authentication

Two equivalent ways to authenticate; every endpoint except `/healthz`, `/readyz`, `/meta`, `/auth/token` and
`/auth/login` requires one of them:

- **Browser session (web UI):** `POST /auth/login` sets an httpOnly, `SameSite=Strict` cookie (`Secure` when
  `SESSION_COOKIE_SECURE=true`). The token is never returned to JavaScript. Every cookie-authenticated request that
  changes state (`POST`, `PATCH`, ...) must send `X-Mandate-CSRF: 1`, otherwise it gets 403.
- **API clients:** `POST /auth/token` (OAuth2 password form) returns a bearer token; send
  `Authorization: Bearer <jwt>`. A non-bearer `Authorization` header is rejected, never replaced by the cookie.

Tokens are Ed25519-signed JWTs (`alg=EdDSA`, `kid` header) valid for `JWT_TTL_MINUTES`. Roles are re-read from the
database on every request, so deactivation or a role/region change revokes existing sessions immediately.
Sign-in is throttled per account (5 failures) and per source IP (20) within 15 minutes: further attempts get
**429** with `Retry-After`, and every refusal is audited.

Errors are JSON `{"detail": "..."}`; 404 is used for "not found or not visible" so existence is not revealed.
Unexpected errors return `{"detail": "internal error", "trace_id": "..."}` without a stack trace.

## Auth, admin and operations

| Method | Path | Who | Notes |
|---|---|---|---|
| POST | `/auth/login` | anyone | JSON `{username, password}` + `X-Mandate-CSRF: 1`. Sets the session cookie; returns `{user, expires_in}`. Same 401 for unknown user and wrong password; 429 when throttled. |
| POST | `/auth/logout` | anyone | Clears the session cookie (needs `X-Mandate-CSRF: 1`). |
| POST | `/auth/token` | anyone | OAuth2 password form (`username` = user id or email, `password`). Returns `access_token`, `expires_in`, `user`. |
| GET | `/auth/me` | any user | The current user. |
| GET | `/admin/users` | admin | Users without password hashes. |
| POST | `/admin/users` | admin | `{user_id, email, display_name, role, region, password}`; password needs 12+ chars, mixed case and a digit; reps and managers need a real region. 409 on duplicate id/email. Audited. |
| PATCH | `/admin/users/{user_id}` | admin | `{role?, region?, active?}`; admins cannot change their own account; audited. |
| POST | `/admin/users/{user_id}/password` | admin | `{password}` (same policy); 204; audited. |
| GET | `/healthz` | anyone | Liveness. |
| GET | `/readyz` | anyone | Readiness (database reachable, agent initialised); 503 otherwise. |
| GET | `/meta` | anyone | `{llm_provider, llm_model, fake_llm, environment, demo_mode}`. |

## Chat and runs

`POST /chat` with `{"message": "..."}` (max 2000 chars) returns `text/event-stream`. Each event is
`event: <type>` + `data: {"event", "name", "latency_ms", "data"}`:

| Event | `name` / `data` |
|---|---|
| `run` | `{run_id, llm_provider, llm_model}` (first event) |
| `node` | graph node finished; `data` = counts (quotes, evidence, findings, proposed_actions, ...) |
| `llm` | LLM task (`classify`, `plan`, `analyze`, `draft`, `summarize`); `data` = model, input/output tokens, `estimated` |
| `tool` | tool call; `data.decision` = `allowed` or `denied` (+ `reason`), `data.status` |
| `approval_pending` | the graph reached the approval gate |
| `approval_required` | final event when paused: `data` = `{approval_id, actions[], answer, ...report}` |
| `final` | final event when done: `data` = `{answer, status, ...report}` |
| `error` | `data.message` (timeouts and failures; never a stack trace) |

`report` fields (all permission-filtered before they are sent): `intent`, `total_matches`, `quotes[]` (compact
rows; `margin_pct` only for finance), `findings[]` (`reason`, `label`, `quote_ids`, `citations`), `results[]`
(executed actions) and `blocked_proposals`. The same report is stored as a `report` event on the run.

| Method | Path | Who | Notes |
|---|---|---|---|
| GET | `/runs` | any user | Own runs: status, intent, tokens, estimated cost, latency, trace id. |
| GET | `/runs/{run_id}` | owner, or an approver who may see its approval | `{run, events[], approval}`; events carry per-node/LLM/tool latency. |

## Approvals

| Method | Path | Who | Notes |
|---|---|---|---|
| GET | `/approvals?status_filter=pending` | business roles | Own requests plus requests the caller may decide (`can_decide`). |
| GET | `/approvals/{id}` | requester or eligible approver | Card: actions (tool, args, rationale, source documents), plus `eligibility` per quote for approvers (computed by the MCP server). |
| POST | `/approvals/{id}/decision` | a different manager/finance user | Body: `{"decision": "approve"|"reject", "comment"?, "actions": [{"action_id", "decision", "edits"?}]}`. 403 self-approval / no rights / not eligible under the matrix; 404 not visible; 409 already decided; 422 invalid edit (e.g. recipient not allowed). On success executes approved actions and returns `{run_id, status, answer, results[]}`. |
| POST | `/approvals/{id}/resume` | requester or approver | Idempotent: continues a paused graph after a crash; never re-executes. |

## Audit

| Method | Path | Who | Notes |
|---|---|---|---|
| GET | `/audit?run_id&actor_id&tool&event&decision&before_id&limit` | auditor, admin | Newest first; arguments are redacted. |
| GET | `/audit/verify` | auditor, admin | `{ok, checked, first_bad_id, reason}` from recomputing the hash chain. |

## MCP server (internal, `/mcp`, streamable HTTP, JSON responses)

Every call needs `Authorization: Bearer <Mandate JWT>`; requests without a valid token get HTTP 401 at the
transport. The MCP server verifies tokens with the public key only and uses its own least-privilege database role.
`GET /healthz` (liveness) and `GET /readyz` (database reachable) are unauthenticated.
Tool results are `{"ok": true, "data": ...}` or `{"ok": false, "error": {"code", "message"}}`.

| Tool | Risk | Arguments | Notes |
|---|---|---|---|
| `search_quotes` | read | status, min/max_amount_usd, min_days_pending, region, customer_ref, owner_id, limit | Only quotes the caller may see; margin for finance only. |
| `get_quote` | read | quote_id | With notes; `not_found` if missing or not visible. |
| `get_customer` | read | customer_ref | Reps: only customers they have quotes for. |
| `get_approval_status` | read | quote_id, requester_id? | Assigned approver; with `requester_id`, whether the caller may approve that requester's actions. |
| `get_approval_matrix` | read | none | Rules from the legacy system. |
| `send_followup_email` | write_external, approval | quote_id, to, subject, body + approval_id, action_id, idempotency_key | Recipient must be the quote's customer contact or an internal user. |
| `add_quote_note` | write_internal, approval | quote_id, note + execution fields | |
| `reassign_approver` | write_internal, approval | quote_id, new_approver_id + execution fields | New approver must be eligible under the matrix. |
| `update_quote_status` | write_internal, approval | quote_id, status (DRAFT, PENDING_APPROVAL, EXPIRED, SENT) + execution fields | Cannot approve or reject quotes. |

Write tools require an `exec` token for the requester bound to `approval_id`, and an `approved_actions` row whose
argument hash matches; the server re-checks separation of duties and the approval matrix before executing.

## Legacy system (internal, port 8001)

XML only; `POST /api/v1/AUTH.LOGIN` (CLIENT_ID, CLIENT_SECRET, ACT_AS) returns `SESS_TOK` valid for 600 s; send it
as `X-Sess-Tok`. `GET QT.LIST` (OFFSET, MAX <= 50, QT_STAT), `QT.GET`, `CUST.GET`, `APPR.STAT`, `APPR.RULES`;
`POST QT.NOTE.ADD`, `QT.STAT.UPD`, `APPR.REASGN`, `MAIL.SEND` (all require IDEM_KEY). Application errors are HTTP
200 with `<RC>E4xx</RC>`. Status codes: 10 DRAFT, 20 PENDING_APPROVAL, 30 APPROVED, 40 REJECTED, 50 EXPIRED, 60 SENT.
