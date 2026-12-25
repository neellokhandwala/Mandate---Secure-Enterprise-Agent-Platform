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
| T12 | Token forgery | Ed25519 (EdDSA) signatures; only agent-api holds the private key, every verifier holds public keys only; algorithm fixed server-side (HS256 key-confusion and `alg=none` rejected); `kid`-based rotation; issuer/audience/tenant/expiry checked; role re-read from DB per request (deactivation revokes) | `test_auth.py` (incl. key confusion, rotation, verifier-only), `test_deactivation_and_role_change_revoke_existing_tokens` |
| T13 | Audit tampering | Append-only via grants + triggers for every app role; hash chain; `/audit/verify` pinpoints the first bad row; `scripts/audit_anchor.py` exports the head hash off-database so even a full, consistent recomputation by a superuser is detected | `test_verify_detects_tampering_through_the_api`, `test_deleting_a_row_is_detected`, `test_audit_log_is_append_only_for_app_role`, `test_anchor_detects_a_fully_recomputed_chain` |
| T14 | Hostile XML from the legacy system | `defusedxml`; structured errors only | `test_malformed_and_hostile_xml_rejected` |
| T15 | Backend instability causes partial or duplicate writes | Retries only with idempotency keys; timeouts; structured `unavailable` errors | `test_chaos_mode_is_absorbed_by_retries`, legacy client unit tests |
| T16 | Runaway agent (cost / loops) | Per-run tool-call cap, run timeout, max actions per approval, recursion limit | `test_tool_call_cap_and_timeout_are_enforced` |
| T17 | Approval card shows one user's data to another | Web query cache cleared on login, logout and session expiry | `App.test.tsx`, Phase 7 walkthrough |
| T18 | SQL injection | Bound parameters everywhere; dynamic SQL only from fixed column names; tsquery built from sanitised words | `test_tsquery_is_sanitised`, ruff `S608` review |
| T19 | Session token theft via XSS | Browser sessions use an httpOnly, SameSite=Strict cookie (`Secure` required in production); the token is never exposed to JavaScript; the web image serves a strict CSP (no inline script or style) | `test_browser_login_sets_hardened_cookie_and_hides_token`, `web/nginx.conf` |
| T20 | Cross-site request forgery | SameSite=Strict cookie plus a required `X-Mandate-CSRF` header on every state-changing cookie request; the API is same-origin (no CORS by default) | `test_cookie_requests_that_change_state_need_the_csrf_header` |
| T21 | Password guessing | Per-account (5 failures) and per-IP (20) throttling in a 15-minute window, HTTP 429 + audit row; constant-time-ish dummy hash for unknown users; password policy (12+ chars, mixed case, digit) for admin-created accounts | `test_login_throttling_*`, `test_admin_user_lifecycle` |
| T22 | A compromised MCP server mints tokens or forges approvals | MCP holds only the public key and runs as `mcp_app`: no access to password hashes, cannot insert/alter approval requests or approved actions, can only mark actions executed | `test_mcp_db_role_is_least_privilege`, `test_verifier_needs_only_the_public_key` |
| T23 | A service leaks secrets it never needed | Per-service secret scoping (`mandate_common.runtime.SERVICE_SECRETS`) in compose, the native runner and test/eval harnesses | `test_each_service_only_keeps_the_secrets_it_needs` |
| T24 | Insecure production configuration | `APP_ENV=production` refuses to start with placeholder secrets, non-Secure cookies, chaos mode, a fake LLM or a demo password | `test_production_refuses_placeholders_and_insecure_settings` |
| T25 | Clickjacking, MIME sniffing, referrer leaks | Security headers on every API response (CSP `default-src 'none'`, `X-Frame-Options: DENY`, `nosniff`, `no-referrer`, `no-store`, HSTS with secure cookies) and in nginx | `test_security_headers_and_readiness` |

## Closed in the hardening pass

| Former gap | Now |
|---|---|
| agent-api and mcp-server shared one DB role | Separate `mcp_app` role with column-level and table-level least privilege (T22) |
| HS256 shared secret | Ed25519; verifiers cannot mint tokens; key rotation via `kid` (T12) |
| Audit chain could be fully recomputed by a superuser | Off-database anchors (`scripts/audit_anchor.py`) detect it, if anchors are stored where DB admins cannot write (T13) |
| Tokens in sessionStorage, no CSP | httpOnly SameSite=Strict cookie, CSRF header, strict CSP in the web image (T19, T20) |
| No login throttling | Per-user and per-IP throttling with audit (T21) |
| Admin could not create users or reset passwords | `POST /admin/users`, `POST /admin/users/{id}/password`, password policy, all audited |

## Known gaps (honest list)

1. **The legacy system trusts its integration client.** Anyone holding `LEGACY_CLIENT_SECRET` (or a compromised
   mcp-server) can read and write all legacy data. Row-level security lives only in the MCP server.
2. **agent-api is the identity provider.** It holds the signing key and the role that records approvals, so a fully
   compromised agent-api can still mint an approver's token or insert an approval record. The MCP server's
   re-checks (separation of duties, matrix, recipients, argument hash) still apply. A real IdP (OIDC, optional
   Phase 10) plus approvals signed by the approver's own session would close this.
3. **Matrix eligibility leaks one bit of margin.** A manager who sees "requires finance_approver" (or a finance
   approver assigned to a quote <= $100k) can infer margin < 20%.
4. **Audit anchors must be stored off-database by the operator** (WORM bucket, ticket, signed email); the script
   only writes files. Anchors are not signed.
5. **No TLS termination is included**; deploy behind an HTTPS ingress and set `SESSION_COOKIE_SECURE=true`
   (enforced when `APP_ENV=production`). No MFA.
6. **Login throttling is per account and per source IP only**; a distributed guessing attack below both limits is
   slowed, not stopped. Behind a proxy the client IP comes from `X-Forwarded-For`, so only trusted proxies may sit
   in front of agent-api.
7. **Real-LLM behaviour is unmeasured.** No API key was available, so only the mock suite was run. The security
   invariants are enforced in code and hold for any model output; functional quality of a real model is unknown.
8. **Mock functional metrics are not a model-quality signal.** The scripted fake LLM was written alongside the
   cases, so its 100% functional pass rate shows the pipeline works, not that an LLM would reason well.
9. **Regex-based output filtering** can miss secrets in unusual formats.
10. **Document ACLs are copied at ingestion**; changing a document's ACL requires re-ingesting it.
11. **Single tenant.** `tenant_id` is carried and checked everywhere, but multi-tenant isolation is untested.
12. **Docker artifacts are verified only in CI** (no Docker on the development machine); the CI `compose` job
    builds and starts every image (including the nginx web image and its CSP), seeds it and runs the smoke test.
13. Model-written prose (not facts, which are built deterministically) could still be misleading; the approval
    card and system status line are the authoritative views.
