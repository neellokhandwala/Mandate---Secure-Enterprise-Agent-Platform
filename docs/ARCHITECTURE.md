# Mandate architecture

Mandate lets employees question and act on a legacy quoting system through an LLM agent, while every
permission, approval and side effect is decided by deterministic code. This document describes the moving
parts; [THREAT_MODEL.md](THREAT_MODEL.md) describes what they defend against.

## Components

```mermaid
flowchart LR
    U[Browser<br/>React + TanStack Query] -- httpOnly session cookie, SSE, same origin /api --> N[nginx web :5173<br/>static app + strict CSP]
    N -- /api proxy --> A
    subgraph agent-api [agent-api :8000 FastAPI]
      A[Auth + routers] --> G[LangGraph workflow]
      G --> TG[ToolGateway<br/>allowlist, write block, cap]
      TG --> RAG[Permission-aware RAG<br/>pgvector + full-text]
      G --> V[Proposal validator]
      A --> AP[Approvals service<br/>SoD + matrix + edits]
    end
    TG -- user's JWT + traceparent + run id --> M
    AP -- exec token bound to approval --> M
    subgraph mcp-server [mcp-server :8002 FastMCP streamable HTTP]
      M[Tools: 5 read, 4 gated write] --> LC[Legacy client<br/>sessions, retries, XML to JSON]
    end
    LC -- XML, X-Sess-Tok --> L[legacy-system :8001<br/>FastAPI, XML, CHAOS_MODE]
    subgraph postgres [Postgres 16 + pgvector]
      S1[(legacy schema)]
      S2[(app schema: users, documents,<br/>doc_chunks, runs, approvals,<br/>audit_log hash chain)]
      S3[(lg_checkpoints)]
    end
    L --> S1
    A --> S2
    G -. checkpoints .-> S3
    M -- audit + approved_actions --> S2
```

| Service | Responsibility | DB role |
|---|---|---|
| `legacy-system` | Deliberately legacy: XML, cryptic fields (`QT_ID`, `AMT_CENTS`), numeric status codes, 10-minute sessions, 50-row pages, HTTP-200 errors, `CHAOS_MODE` (random 503s and delays). Trusts its integration client; no row-level security. | `legacy_app` (legacy schema only) |
| `mcp-server` | The only path to legacy data. Verifies the forwarded JWT with the **public key only** (it cannot mint tokens), applies the role allowlist, region/ownership filters and margin masking, re-checks approvals for writes, retries with backoff, writes audit rows. | `mcp_app` (no password hashes; cannot create or alter approvals; may only mark approved actions executed) |
| `agent-api` | Sign-in (cookie sessions for browsers, OAuth2 password flow for API clients; Ed25519 JWT issuer), login throttling, chat (SSE), LangGraph workflow, permission-aware RAG, approvals, runs, audit viewer, admin user management, cost tracking. | `mandate_app` |
| `web` | Login, assistant with live activity, approval inbox and review, run history and details, audit log, user administration. In Docker: static build served by unprivileged nginx with a strict CSP, proxying `/api` to agent-api. | none |
| `postgres` | Legacy tables, app tables, vectors, LangGraph checkpoints. Migrations run as the superuser; services use least-privilege roles. | |

Code layout: `packages/mandate-common` holds everything security-relevant that more than one service needs
(settings, JWT, the permission module, approval matrix, audit chain, redaction, write-tool argument models).

## Agent workflow (LangGraph)

```mermaid
stateDiagram-v2
    [*] --> classify_intent
    classify_intent --> plan
    plan --> gather_data
    gather_data --> analyze: delay analysis
    gather_data --> draft_actions: explicit action / follow-ups
    gather_data --> summarize: lookup, policy, no access, nothing found
    analyze --> draft_actions: follow-ups requested
    analyze --> summarize
    draft_actions --> approval_gate: valid proposals exist
    draft_actions --> summarize: nothing to approve
    approval_gate --> execute_actions: approved (read from DB)
    approval_gate --> summarize: rejected
    execute_actions --> summarize
    summarize --> [*]
```

| Node | LLM task | What code enforces |
|---|---|---|
| classify_intent | `classify` (intent, filters, quote ids) | quote id format |
| plan | `plan` (read tool calls) | nothing yet: the plan is only a proposal |
| gather_data | none | ToolGateway: role allowlist, write tools always denied, per-run call cap, audit; MCP enforces row scope; RAG filters in SQL; documents wrapped as `<untrusted_document>` |
| analyze | `analyze` (group by reason, cite) | reasons must be known codes; quote ids must have been retrieved; citations must be retrieved documents of that quote, otherwise dropped; a reason with no valid citation becomes "unknown" |
| draft_actions | `draft` (emails, notes, reassignment) | tool allowlist, quote in requester's scope, Pydantic argument models, recipient allow-list, output filter, de-duplication, max 48 actions; creates `approval_requests` row |
| approval_gate | none | LangGraph `interrupt`; state persisted in Postgres; on resume the decision is read from the DB, never from the resume payload |
| execute_actions | none | requester must still be active; short-lived `exec` token bound to the approval; MCP re-validates everything; idempotency keys |
| summarize | `summarize` (prose) | output filter (secrets, non-allowed emails) + an authoritative "System status" line from recorded state |

## Demo sequence

```mermaid
sequenceDiagram
    actor M as Regional manager (EMEA)
    participant API as agent-api
    participant MCP as mcp-server
    participant L as legacy-system
    participant DB as Postgres
    actor F as Finance approver
    M->>API: POST /chat (JWT)
    API->>MCP: search_quotes (manager's own JWT)
    MCP->>L: QT.LIST pages (session per user)
    MCP-->>API: 18 EMEA quotes, margin masked
    API->>DB: hybrid search per quote, ACL in WHERE
    API->>API: analyze + draft, validate proposals
    API->>DB: approval_requests (pending), checkpoint
    API-->>M: SSE: findings with citations, approval_required
    M->>API: approve own request
    API-->>M: 403 separation of duties
    F->>API: GET /approvals/{id}
    API->>MCP: get_approval_status(quote, requester) per quote (finance JWT)
    F->>API: POST decision (approve, edit, reject per action)
    API->>DB: approved_actions (args hash, idempotency key)
    API->>MCP: write tools with exec token
    MCP->>DB: re-check approval, SoD, matrix, recipient
    MCP->>L: MAIL.SEND / QT.NOTE.ADD with IDEM_KEY
    API-->>F: 41/41 executed, final answer
```

## Permission model

```mermaid
flowchart TB
    T[JWT: sub, role, region, tenant_id] --> C{permissions.py}
    C --> Q[can_view_quote<br/>rep: own, manager: region, finance: all]
    C --> D[can_view_document / document_acl_sql<br/>rank, sensitivity, owner, region]
    C --> MM[mask_quote<br/>margin for finance only]
    C --> TA[TOOL_ALLOWLIST per role]
    C --> AP[check_approval<br/>approver role, SoD, region, matrix]
    Q --> MCP[mcp-server]
    MM --> MCP
    D --> RAG[RAG SQL WHERE]
    TA --> GW[ToolGateway + MCP]
    AP --> API[agent-api decision] & MCP2[mcp-server execution]
```

Defense in depth: (1) the MCP server checks role, region and ownership on every call and masks fields;
(2) RAG applies the ACL inside the SQL of both the vector and the full-text query; (3) agent-api enforces
separation of duties and the approval matrix; (4) the tool allowlist is enforced by the gateway and again by
the MCP server; (5) write tools need an approval record whose argument hash matches, checked by the MCP server;
(6) each service runs with its own database role and receives only the secrets it needs (only agent-api holds
the JWT signing key).

## Security configuration

- **Keys and secrets:** `python scripts/gen_secrets.py` creates `.env` with random passwords and a fresh Ed25519
  keypair (`--rotate-jwt` rotates the signing key and keeps the old public key valid until tokens expire).
- **Secret scoping:** `mandate_common.runtime.SERVICE_SECRETS` lists what each service may see; docker-compose, the
  native runner and the test/eval harnesses blank everything else in that service's environment.
- **Production mode:** `APP_ENV=production` refuses to start with placeholder secrets, non-Secure cookies, chaos
  mode, a fake LLM or a demo password. TLS terminates at an ingress in front of the `web` service.
- **Audit anchors:** `python scripts/audit_anchor.py export` writes the chain head to a file meant to be copied to
  storage the database administrators cannot modify; `check` verifies the chain against every anchor.

## Data

- `legacy.*`: `cust_mst`, `qt_hdr` (cents, basis points, status codes), `qt_note`, `mail_outbox` (the mock
  outbox), `appr_rule`, `sess`, `idem` (idempotency keys).
- `app.users`, `app.login_attempts` (throttling), `app.documents` (ACL metadata), `app.doc_chunks` (384-d bge-small
  vectors, generated tsvector, copied ACL columns), `app.embedding_cache`.
- `app.approval_requests` (one per run, actions JSON with sources), `app.approved_actions` (final args, args
  hash, idempotency key, execution result; CHECK approver <> requester).
- `app.runs` (status, model, prompt version, tokens, estimated cost, latency, trace id), `app.run_events`
  (per node/LLM/tool latency).
- `app.audit_log`: append-only (grants + triggers), `prev_hash`/`row_hash` chain, written by both services under
  an advisory lock.
- `lg_checkpoints.*`: LangGraph Postgres checkpointer tables.

## Observability

An OpenTelemetry SDK tracer is always installed; exporters (console, OTLP/HTTP, Langfuse) are opt-in. agent-api
spans cover the HTTP request, each graph node, each LLM call (token attributes) and each tool call; the MCP
server continues the caller's W3C trace. Audit rows from both services carry the same `trace_id` and `run_id`
(verified by `test_trace_id_and_run_id_are_shared_across_services`). Costs are tokens x placeholder prices in
`config/pricing.yaml` and are always labelled estimates.

## Running

`python scripts/gen_secrets.py` once, then `docker compose up` starts postgres, migrations, legacy-system,
mcp-server, agent-api and web (only web on :5173 and agent-api on loopback :8000 are published); `docker compose
run --rm seed` loads data. Without Docker, `scripts/tasks.py` runs the same services as native processes
against Postgres + pgvector from the `pgserver` wheel, with Vite proxying `/api` (this is how everything was
verified on the development machine; see PROGRESS.md).
