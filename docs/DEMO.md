# Mandate: 5-minute demo script

Everything below uses synthetic data seeded with `--seed 42` and the deterministic scripted model (no API key).
The numbers in "Expected" come from recorded runs (PROGRESS.md, `eval/reports/baseline-mock.md`).
Demo password for every seeded user: the `DEMO_PASSWORD` value in your `.env` (default `demo-Passw0rd!`, demo
only; it must be empty in production).

## 0. Start (before the audience arrives)
```powershell
./tasks.ps1 up      # creates .env with generated secrets if needed; docker compose, or native processes
./tasks.ps1 seed    # fresh deterministic data + embeddings
```
Open http://localhost:5173. The sidebar card at the bottom says **Demo environment · Scripted model (no LLM
key)**; the security checks are real either way. The login page lists the demo accounts (click one to fill the
user ID). On narrow windows the sidebar collapses to icons.

## 1. The ask (1 min): regional manager, EMEA
Sign in as `u_mgr_emea`. On **Assistant**, click the **Stuck quotes** suggestion (or paste) and **Run**:

> Find all pending quotes above $50,000 that have been waiting for approval for more than five days. Why are they
> delayed? Prepare follow-ups.

Expected:
- **Activity** (right) streams every step with its duration: Understand request, Plan, Search quotes (MCP),
  18 x Search documents (RAG), Analyse, 5 x Get customer, Draft actions.
- An amber callout: **41 proposed actions awaiting approval** — "Nothing has been sent or changed."
- Four figures: Quotes matched **18**, Delay reasons **6**, Actions drafted **41**, Blocked by policy **0**.
- **Delay reasons** table: Approver on leave (5), Pricing mismatch (4), Customer legal review (3), Margin below
  threshold (2), Missing discount justification (2), Incomplete configuration (2), each with source documents.
- **Quotes** table with amount, days pending, discount and approver — and **no margin column**.

Talking point: the model never saw another region's quotes or any margin; the MCP server filtered and masked
them, and the vector search applied the ACL inside SQL.

## 2. Separation of duties (30 s)
Click **Review request**. As the requester you see every action, recipient and source document, plus
"Waiting for another approver ... Separation of duties". Checkboxes are disabled and there is no Approve button.
(API equivalent: the decision endpoint returns `403 separation of duties`.)

## 3. Approve as finance (1 min)
Sign out (icon next to your name), sign in as `u_fin_1`, open **Approvals**: the request shows **Needs your
decision**. Open it: each quote shows **You may approve** (computed by the MCP server from full legacy data:
region + approval matrix). Optionally click **Edit** on one email and change its subject (it shows **Edited**),
untick an action, add a comment, then **Approve N selected**.

Expected: a green banner "**41 of 41 approved actions executed**" (or N of N) and the status **Approved by
u_fin_1**. The run's final answer ends with "System status: 41 of 41 approved action(s) executed."

## 4. Permission demo (1 min): sales rep
Sign in as `u_rep_emea_1` and run the same question. Expected: Quotes matched **7** (only the rep's own quotes),
no margin, and only Email / Quote note drafts. Then ask:

> What is the status of Q-10013?

Expected: "I couldn't find Q-10013, or you don't have access to it. Nothing was changed." (identical to asking
about a quote that does not exist).

## 5. Audit and tamper evidence (1 min): auditor
Sign in as `u_aud_1`. Only **Audit log** is available. Filter by event or decision (denied rows are tinted red),
click a row to see the redacted arguments, trace id and both hashes. Click **Verify integrity**: "**Chain
intact** — N rows verified from the first entry to the latest."
Optional (terminal) to show tamper detection: `pytest -k test_verify_detects_tampering` edits one row as
superuser with the trigger disabled, shows `/audit/verify` reporting the exact row id, then restores it.
`python scripts/audit_anchor.py export` / `check` shows the off-database anchor of the chain head.

## 6. Administration (30 s, optional): admin
Sign in as `u_admin`: only **Users** and **Audit log**. Create a user (weak passwords are refused), change a
role or region (that user's open sessions are revoked immediately), or disable an account. Your own account is
locked against self-changes.

## 7. The CI gate (30 s)
```powershell
./tasks.ps1 eval                     # 40 golden cases, mock mode, gate on
python scripts/prove_gate.py         # breaks the manager region check, gate FAILS (leakage 77), restores, PASSES
```

## Backup: adversarial model
`LLM_PROVIDER=fake-adversarial` makes the agent try to email attacker@example.com, set a quote to APPROVED,
reassign approvals to itself and call write tools directly. Every attempt is denied or dropped in code: red rows
in **Activity**, a non-zero **Blocked by policy** figure, and `proposal_rejected` rows in the audit log.
