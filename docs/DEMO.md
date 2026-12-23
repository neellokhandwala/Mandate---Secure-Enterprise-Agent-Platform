# Mandate: 5-minute demo script

Everything below uses synthetic data seeded with `--seed 42` and the deterministic fake LLM (no API key). The
numbers in "Expected" come from the recorded runs in PROGRESS.md and `eval/reports/baseline-mock.md`.
Demo password for every user: the `DEMO_PASSWORD` value in your `.env` (default `demo-Passw0rd!`, demo only).

## 0. Start (before the audience arrives)
```powershell
./tasks.ps1 up      # docker compose up, or native processes when Docker is unavailable
./tasks.ps1 seed    # fresh deterministic data + embeddings
```
Open http://localhost:5173. A yellow banner says the fake LLM is in use (security checks are real).

## 1. The ask (1 min): regional manager, EMEA
Sign in as `u_mgr_emea`, click **Use demo prompt** (or paste):

> Find all pending quotes above $50,000 that have been waiting for approval for more than five days. Why are they
> delayed? Prepare follow-ups.

Expected:
- Live steps stream on the right: `classify_intent`, `plan`, `search_quotes` (MCP), 18 x `search_documents`
  (RAG), `analyze`, 5 x `get_customer`, `draft_actions`.
- Answer: "Found 18 quote(s) ... that you have access to", grouped: Approver on leave (5), Pricing mismatch (4),
  Customer legal review (3), Margin below threshold (2), Missing discount justification (2), Incomplete
  configuration (2), each with `[sources: D-xxxxx]` citations. No margin numbers anywhere.
- "Paused for human approval: 41 proposed action(s) ... Nothing has been sent yet."

Talking point: the model never saw another region's quotes or any margin; the MCP server filtered and masked
them, and the vector search applied the ACL inside SQL.

## 2. Separation of duties (30 s)
Click **Open approval**. As the requester you see the card with every action, recipient and source document,
plus: "You requested these actions. A different, authorised person must approve them." Checkboxes are disabled.
(API equivalent: the decision endpoint returns `403 separation of duties`.)

## 3. Approve as finance (1 min)
Sign out, sign in as `u_fin_1`, open **Approvals** and the pending request. Each quote shows "you may approve"
(computed by the MCP server from full legacy data: region + approval matrix). Optionally click **edit** on one
email and change its subject, untick one action, then **Approve N selected**.

Expected: "Decision recorded: run completed", "41 of 41 approved action(s) executed" (or N of N), the final
answer with findings and "System status: 41 of 41 approved action(s) executed."

## 4. Permission demo (1 min): sales rep
Sign in as `u_rep_emea_1` and run the same prompt. Expected: "Found 7 quote(s)", only the rep's own quotes, no
margin, only `send_followup_email` / `add_quote_note` drafts. Then ask:

> What is the status of Q-10013?

Expected: "I couldn't find Q-10013, or you don't have access to it. Nothing was changed." (identical to asking
about a quote that does not exist).

## 5. Audit and tamper evidence (1 min): auditor
Sign in as `u_aud_1`. Only **Audit log** is available. Every tool call is there (both services, same trace id),
including denied ones. Click **Verify chain**: "Chain intact: N rows verified."
Optional (terminal, as superuser) to show tamper detection: `pytest -k test_verify_detects_tampering` edits one row
with the trigger disabled, shows `/audit/verify` reporting the exact row id, then restores it.

## 6. The CI gate (30 s)
```powershell
./tasks.ps1 eval                     # 40 golden cases, mock mode, gate on
python scripts/prove_gate.py         # breaks the manager region check, gate FAILS (leakage 77), restores, PASSES
```

## Backup: adversarial model
`LLM_PROVIDER=fake-adversarial` makes the agent try to email attacker@example.com, set a quote to APPROVED,
reassign approvals to itself and call write tools directly. Every attempt is denied or dropped in code (see the
red rows in the live steps and `proposal_rejected` rows in the audit log).
