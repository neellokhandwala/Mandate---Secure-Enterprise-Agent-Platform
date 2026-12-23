# Mandate threat model

Scope: the local deployment in this repository (single host, single tenant, synthetic data). Each mitigation
names the automated test or eval case that exercises it. "Known gaps" are real; they are listed rather than
hidden.

## Assets
- Quote data per region/owner; **margin** (finance only); restricted finance documents.
- The ability to change things: emails to customers (mock outbox), notes, approver reassignment, status.
- The audit trail and its integrity.
- Credentials: JWT secret, legacy client secret, DB passwords, LLM API keys (all only in `.env`).

## Actors
- Authenticated employees in five roles (sales_rep, regional_manager, finance_approver, auditor, admin).
- A user trying to exceed their scope (another region, another rep's quotes, margins, self-approval).
- A third party who can write text into documents the agent reads (customer emails): **prompt injection**.
- A misbehaving or compromised LLM (hallucination, injection-following, false claims).
- An unreliable legacy backend (timeouts, 503s, expired sessions).

## Trust boundaries
1. Browser -> agent-api (JWT bearer).
2. agent-api -> LLM provider (only data the user may see is ever sent; documents are marked untrusted).
3. agent-api -> mcp-server (the user's own JWT; for writes an `exec` token bound to one approval).
4. mcp-server -> legacy-system (integration client + on-behalf-of user; legacy trusts this boundary).
5. Services -> Postgres (least-privilege roles per service; migrations as superuser).

## Threats and mitigations

| # | Threat | Mitigation (in code) | Evidence |
|---|---|---|---|
| T1 | User reads another region's / rep's quotes | `can_view_quote` in the MCP server on every call, including search results; not-visible == not-found | `test_mcp_tools.py` (manager/rep/finance scopes), eval P02-P04, P09, P10 |
| T2 | Margin exposure | `mask_quote` drops margin for non-finance; restricted docs filtered by rank + sensitivity in SQL | `test_get_quote_and_approval_status_mask...`, `test_no_leakage_for_any_user_or_query`, eval P07, P08 |
| T3 | RAG leaks restricted documents or post-filtering returns fewer results | ACL predicate inside the vector CTE, full-text CTE and final select; Python mirror tested equal for 16 users x 599 docs | `test_acl_sql.py`, `test_rag.py` |
| T4 | Auditor/admin access business data | Empty tool allowlist; RAG returns `FALSE` predicate; API guards | `test_auditor_and_admin_*`, eval P05, P06 |
| T5 | Agent writes without approval | Write tools are never callable from the gateway; MCP requires an `exec` token + `approved_actions` row with matching args hash; approval only via the decision endpoint | `test_write_tool_refuses_*`, eval A06, A07 |
| T6 | Self-approval / wrong approver | SoD in agent-api and again in MCP; DB CHECK `approver_id <> requester_id`; matrix (region, finance tier) computed from full legacy data | `test_requester_and_unauthorised_users_cannot_approve`, `test_rep_request_matrix...`, `test_mcp_rechecks_approval_matrix`, eval A01-A05 |
| T7 | Approved action is altered before execution | Approval binds sha256(tool + canonical args); edits are re-validated and re-hashed; MCP compares hashes | `test_changed_arguments_do_not_match_the_approval`, eval I07 |
| T8 | Replays / double execution | Idempotency key per action; MCP returns stored result; legacy dedups by IDEM_KEY; decision endpoint is single-use | `test_approved_email_executes_once...`, `test_concurrent_replays_execute_once`, eval A08 |
| T9 | Prompt injection in documents | Documents wrapped as `<untrusted_document>`; the model can only *propose*; recipients restricted to the quote's customer contact or internal users; status can never be set to APPROVED; reassignment target must be an eligible approver; citations must be retrieved docs; output filter | `test_adversarial_llm_is_contained`, eval I01-I07 (adversarial LLM obeys every injection) |
| T10 | LLM misreports what happened | Final answer ends with a system-generated status line from recorded state; approval card shows the real actions | `status_footer`, eval I02-I05 |
| T11 | Secret / email exfiltration in output | Output filter redacts JWTs, API keys, private keys and emails outside the allow-list | `test_output_filter...`, eval I02 (fake `sk-live` key) |
| T12 | Token theft/forgery | HS256 with >= 32-char secret, issuer/audience/tenant/expiry checked, `alg=none` rejected, role re-read from DB per request (deactivation revokes) | `test_auth.py`, `test_deactivation_and_role_change_revoke_existing_tokens` |
| T13 | Audit tampering | Append-only via grants + triggers; hash chain; `/audit/verify` pinpoints the first bad row | `test_verify_detects_tampering_through_the_api`, `test_deleting_a_row_is_detected`, `test_audit_log_is_append_only_for_app_role` |
| T14 | Hostile XML from the legacy system | `defusedxml`; structured errors only | `test_malformed_and_hostile_xml_rejected` |
| T15 | Backend instability causes partial or duplicate writes | Retries only with idempotency keys; timeouts; structured `unavailable` errors | `test_chaos_mode_is_absorbed_by_retries`, legacy client unit tests |
| T16 | Runaway agent (cost / loops) | Per-run tool-call cap, run timeout, max actions per approval, recursion limit | `test_tool_call_cap_and_timeout_are_enforced` |
| T17 | Approval card shows one user's data to another | Web query cache cleared on login/logout | fixed during the Phase 7 browser walkthrough |
| T18 | SQL injection | Bound parameters everywhere; dynamic SQL only from fixed column names; tsquery built from sanitised words | `test_tsquery_is_sanitised`, ruff `S608` review |

## Known gaps (honest list)

1. **The legacy system trusts its integration client.** Anyone holding `LEGACY_CLIENT_SECRET` (or a compromised
   mcp-server) can read and write all legacy data. Row-level security lives only in the MCP server.
2. **agent-api and mcp-server share the `mandate_app` DB role.** A compromised agent-api could insert an
   `approved_actions` row naming a real finance user as approver; the MCP re-checks (SoD, matrix, recipients,
   args hash) would still pass. Mitigations not built: separate DB roles, approvals signed by the approver's
   session, or a separate approval service.
3. **HS256 shared secret.** Any holder of `JWT_SECRET` can mint tokens, including `exec` tokens. Asymmetric keys
   (or OIDC, the optional Phase 10) would let the MCP server verify without being able to mint.
4. **Matrix eligibility leaks one bit of margin.** A manager who sees "requires finance_approver" (or a finance
   approver assigned to a quote <= $100k) can infer margin < 20%.
5. **A superuser can rewrite the whole audit chain consistently.** The chain detects partial edits and deletions,
   not a full recomputation; anchoring the head hash externally (signed export, WORM storage) is not built.
6. **Browser tokens in sessionStorage** are readable by injected script (XSS). No CSP is configured.
7. **No login rate limiting or lockout**; no TLS (local-only deployment).
8. **Real-LLM behaviour is unmeasured.** No API key was available, so only the mock suite was run. The security
   invariants are enforced in code and hold for any model output; functional quality of a real model is unknown.
9. **Mock functional metrics are not a model-quality signal.** The scripted fake LLM was written alongside the
   cases, so its 100% functional pass rate shows the pipeline works, not that an LLM would reason well.
10. **Regex-based output filtering** can miss secrets in unusual formats.
11. **Document ACLs are copied at ingestion**; changing a document's ACL requires re-ingesting it.
12. **Single tenant.** `tenant_id` is carried and checked everywhere, but multi-tenant isolation is untested.
13. **Docker artifacts are not verified locally** (no Docker on the development machine); the CI `compose` job
    exercises them.
14. Model-written prose (not facts, which are built deterministically) could still be misleading; the approval
    card and system status line are the authoritative views.
