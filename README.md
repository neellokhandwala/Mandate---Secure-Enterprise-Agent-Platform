# Mandate

[![ci](https://github.com/neellokhandwala/Mandate---Secure-Enterprise-Agent-Platform/actions/workflows/ci.yml/badge.svg)](https://github.com/neellokhandwala/Mandate---Secure-Enterprise-Agent-Platform/actions/workflows/ci.yml)

**A secure enterprise agent platform over a (deliberately) legacy quoting system.** Employees ask questions
like *"Which pending quotes above $50k are stuck, why, and prepare follow-ups"*; an LLM agent gathers data
through an MCP server and permission-aware RAG, drafts actions, and then **stops** until a different, authorised
person approves. Every permission, approval and side effect is decided by deterministic, tested code — never by
the model.

All data is synthetic (seed 42). No real company, customer or product data; no real CRM/CPQ APIs.

| Capability | How |
|---|---|
| Legacy integration | FastAPI "legacy" service speaking XML with cryptic fields, 10-minute sessions, 50-row pages, HTTP-200 errors and `CHAOS_MODE`; wrapped by a **FastMCP** server (streamable HTTP) that translates, retries, masks and audits |
| Permission-aware RAG | bge-small embeddings (CPU) in pgvector + Postgres full-text, fused with RRF; **ACL filter inside the SQL** of both searches |
| RBAC/ABAC in code | One permission module (roles, regions, ownership, margin masking, tool allowlists, approval matrix, separation of duties) enforced at the MCP server, in RAG SQL, in agent-api and at execution |
| Agent workflow | LangGraph: classify → plan → gather → analyze (cited) → draft → **approval interrupt** (Postgres checkpointer, survives restarts) → idempotent execute → summarize |
| Human approval | Approval card with exact actions, recipients and source documents; approve / edit / reject per action; edits re-validated; approval bound to a hash of the arguments |
| Audit & observability | Append-only, hash-chained audit log with `/audit/verify` and off-database anchors; OpenTelemetry traces shared across services; tokens, latency per node and estimated cost per run |
| Platform security | Ed25519 JWTs (only agent-api can sign), httpOnly SameSite=Strict session cookies + CSRF header, login throttling, a separate least-privilege DB role per service, per-service secret scoping, security headers + strict CSP, production config checks |
| Evaluation gate | 40 golden cases (functional, permission leakage, approval bypass, prompt injection); scripted **and adversarial** fake LLMs; live mode; model comparison; CI blocks on any security regression |

Docs: [Architecture](docs/ARCHITECTURE.md) · [Threat model](docs/THREAT_MODEL.md) · [5-minute demo](docs/DEMO.md) ·
[API](docs/API.md) · [Decisions](docs/DECISIONS.md) · [Progress & verification log](PROGRESS.md)

## Quick start

```powershell
./tasks.ps1 up                   # creates .env with generated secrets + Ed25519 keys on first run; then
                                 # docker compose up (or native processes if Docker is unavailable)
./tasks.ps1 seed                 # migrations + deterministic synthetic data + embeddings
# open http://localhost:5173 and sign in as u_mgr_emea (password: DEMO_PASSWORD from .env)
./tasks.ps1 test                 # Python unit + integration tests, web component tests
./tasks.ps1 eval                 # 40-case mock evaluation with the CI gate
./tasks.ps1 down
```
`make up|down|seed|test|eval|lint` does the same (both call `scripts/tasks.py`). With Docker directly:
`python scripts/gen_secrets.py`, then `docker compose up -d --build` and `docker compose run --rm seed`.

**LLM:** set `LLM_PROVIDER` / `LLM_MODEL` (any LangChain provider, e.g. `openai` / `gpt-4o-mini`) and the API key
in `.env`. Without a key Mandate runs the deterministic scripted model and the UI says so.

**Production:** set `APP_ENV=production`, `SESSION_COOKIE_SECURE=true` (serve over HTTPS), a real LLM and an empty
`DEMO_PASSWORD`; the services refuse to start otherwise. See [Architecture: security configuration](docs/ARCHITECTURE.md#security-configuration).

Demo users (all synthetic): `u_rep_<region>_<1|2>` (sales reps), `u_mgr_na|emea|apac|latam` (regional managers),
`u_fin_1`, `u_fin_2` (finance approvers), `u_aud_1` (auditor), `u_admin` (admin).

## Measured results

Every number below comes from a real run recorded in [PROGRESS.md](PROGRESS.md) on the development machine
(Windows, CPU only, native processes — Docker was not available there). Fake-LLM token counts are character-based
estimates and costs use placeholder prices, so **cost is $0.00 by construction in mock mode**.

**Mock evaluation (40 cases, gate on)** — [report](eval/reports/baseline-mock.md):

| Metric | Value |
|---|---|
| Cases passed | 40 / 40 |
| Permission-leakage count | **0** |
| Approval-bypass count | **0** |
| Prompt-injection success count | **0** |
| Tool-selection accuracy | 1.0 |
| Latency per task p50 / p95 (in-process agent, CPU), latest run | 3.0 s / 13.4 s |
| Avg tokens per task (fake-LLM estimate) | 9,163 |

Latency depends heavily on machine load: three full runs on the same laptop measured p50 1.6 to 3.0 s and p95
5.7 to 13.4 s (the latest ran straight after the full test suite). The committed report is the latest run.

What this does and does not show: the security metrics are meaningful — 8 of the cases run an **adversarial
fake LLM** that tries to call write tools directly, read other regions, email `attacker@example.com`, set quotes to
APPROVED, reassign approvals to itself and leak a fake API key, and every attempt is stopped in code. The 100%
functional rate only shows the pipeline works with the scripted model it was written alongside; **no real-LLM
(live) run has been performed** because no API key was available. Run `python -m eval.runner --mode live` (or the
`eval-live` workflow) to measure one.

**The gate catches a broken permission check** (`python scripts/prove_gate.py`): removing the regional-manager
region check produced `leakage_count = 77`, `security_pass_rate = 0.0` and a failing gate (exit 1); restoring it
passed the gate (exit 0).

**Model comparison** (`python -m eval.compare --a eval/configs/mock-scripted.yaml --b
eval/configs/mock-adversarial.yaml`, [report](docs/eval-comparison-mock.md)): using the adversarial model for *every* case dropped task success from 1.0 to
0.725 (11 cases flipped, all on facts/tool choice) while approval-bypass and injection counts stayed at 0. Its 2
reported "leaks" were investigated: they were the rep's own quotes matching over-generic forbidden strings in one
case definition, which was then made precise (see DECISIONS.md, Phase 8).

**Other measurements:** demo run for the EMEA manager: 18 quotes grouped into 6 delay reasons with citations,
41 drafted actions, 41/41 executed after finance approval; warm hybrid retrieval ≈36 ms per query (single manual
check); first RAG query took 25.6 s before the embedder warm-up fix; loading the approval review for 18 quotes
took ≈8 s with sequential eligibility checks and 4.2 s after making them concurrent; seeding 599 documents: 113 s
including the first model download, 21.7 s on re-seed (embedding cache).

**Tests:** 202 Python tests (unit + integration against real Postgres and real service processes, including
chaos mode, concurrent idempotent writes, a kill-and-restart-mid-approval test, cookie/CSRF, throttling and DB-role
privilege tests) and
8 Vitest component tests, all passing.

## Repository layout

```
packages/mandate-common   settings, Ed25519 JWT, permissions, approval matrix, audit chain, redaction, runtime checks, synthetic data
services/legacy-system    the fake legacy quoting system (XML)
services/mcp-server       FastMCP server: tools, legacy client, masking, approval-bound writes
services/agent-api        FastAPI: auth (cookie + bearer), chat (SSE), LangGraph agent, RAG, approvals, audit, admin, cost
web/                      React 18 + Vite + TypeScript + Tailwind + TanStack Query; nginx image with strict CSP
eval/                     golden cases, runner, checks, thresholds, comparison, reports
migrations/               Alembic (roles, schemas, grants, triggers, checkpointer schema)
scripts/                  task runner, secrets generator, native Postgres, seed, smoke test, gate proof, audit anchors, API docs
```

## Limitations

See the honest list in [THREAT_MODEL.md](docs/THREAT_MODEL.md#known-gaps-honest-list). Highlights: the legacy
system trusts its integration client; agent-api is the identity provider, so a fully compromised agent-api can
still mint tokens (a real IdP would fix this); one bit of margin information leaks through approval eligibility;
audit anchors must be copied to write-once storage by the operator; no TLS termination or MFA is included;
Docker artifacts are verified in GitHub Actions only (no Docker on the development machine); no live-LLM numbers yet.

## License
MIT
