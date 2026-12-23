# Mandate API reference

Machine-readable versions (regenerate with `python scripts/export_api_docs.py`):
[openapi.json](openapi.json) (agent-api) and [mcp-tools.json](mcp-tools.json) (MCP tool catalogue).
Interactive docs: http://localhost:8000/docs when the stack is running.

All agent-api endpoints except `/healthz`, `/meta` and `/auth/token` need `Authorization: Bearer <jwt>`.
Errors are JSON `{"detail": "..."}`; 404 is used for "not found or not visible" so existence is not revealed.

## Auth and admin

| Method | Path | Who | Notes |
|---|---|---|---|
| POST | `/auth/token` | anyone | OAuth2 password form (`username` = user id or email, `password`). Returns `access_token`, `expires_in`, `user`. Same 401 for unknown user and wrong password. |
| GET | `/auth/me` | any user | Claims of the current token. Tokens are revoked immediately on deactivation or role/region change. |
| GET | `/admin/users` | admin | Users without password hashes. |
| PATCH | `/admin/users/{user_id}` | admin | `{role?, region?, active?}`; admins cannot change their own account; audited. |
| GET | `/meta` | anyone | `{llm_provider, llm_model, fake_llm, notice}`; the UI shows a banner when the fake LLM is active. |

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
| `approval_required` | final event when paused: `data` = `{approval_id, actions[], answer}` (interim findings) |
| `final` | final event when done: `data` = `{answer, status}` |
| `error` | `data.message` (timeouts and failures; never a stack trace) |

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

## MCP server (`/mcp`, streamable HTTP, JSON responses)

Every call needs `Authorization: Bearer <Mandate JWT>`; requests without a valid token get HTTP 401 at the
transport. Tool results are `{"ok": true, "data": ...}` or `{"ok": false, "error": {"code", "message"}}`.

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
