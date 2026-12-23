from __future__ import annotations

from datetime import UTC, datetime, timedelta

from mandate_common.audit import GENESIS_HASH, compute_row_hash, verify_rows
from mandate_common.redact import REDACTED, filter_output, redact_args


def _chain(n: int) -> list[dict]:
    rows, prev = [], GENESIS_HASH
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    for i in range(n):
        r = {
            "id": i + 1,
            "ts": t0 + timedelta(seconds=i),
            "tenant_id": "t",
            "source": "s",
            "event": "e",
            "actor_id": f"u{i}",
            "actor_role": "r",
            "run_id": None,
            "trace_id": None,
            "tool": "x",
            "args_json": "{}",
            "decision": "allowed",
            "result_status": "ok",
            "detail": None,
            "prev_hash": prev,
        }
        r["row_hash"] = compute_row_hash(prev, r)
        prev = r["row_hash"]
        rows.append(r)
    return rows


def test_intact_chain_verifies():
    assert verify_rows(_chain(5)).ok


def test_modified_row_is_detected():
    rows = _chain(5)
    rows[2]["decision"] = "denied"
    rep = verify_rows(rows)
    assert not rep.ok and rep.first_bad_id == 3 and "modified" in rep.reason


def test_deleted_or_reordered_rows_are_detected():
    rows = _chain(5)
    rep = verify_rows(rows[:2] + rows[3:])
    assert not rep.ok and rep.first_bad_id == 4 and "removed" in rep.reason
    swapped = [*rows[:1], rows[2], rows[1], *rows[3:]]
    assert not verify_rows(swapped).ok


def test_rehashing_a_modified_row_still_breaks_the_next_link():
    rows = _chain(4)
    rows[1]["actor_id"] = "mallory"
    rows[1]["row_hash"] = compute_row_hash(rows[1]["prev_hash"], rows[1])
    rep = verify_rows(rows)
    assert not rep.ok and rep.first_bad_id == 3


def test_redact_args_hides_secrets_and_truncates_long_text():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1X3JlcCJ9.c2lnbmF0dXJlc2lnbmF0dXJl"
    out = redact_args(
        {
            "password": "p",
            "api_key": "k",
            "nested": {"Authorization": "Bearer x"},
            "note": f"token {jwt}",
            "body": "x" * 500,
            "quote_id": "Q-10001",
        }
    )
    assert out["password"] == out["api_key"] == out["nested"]["Authorization"] == REDACTED
    assert jwt not in out["note"]
    assert len(out["body"]) < 300 and "sha256=" in out["body"]
    assert out["quote_id"] == "Q-10001"


def test_output_filter_redacts_secrets_and_unlisted_emails():
    text = "Contact a@ok.example or attacker@example.com. key sk-live-ABCDEFGHIJKLMNOP1234"
    out = filter_output(text, {"a@ok.example"})
    assert "a@ok.example" in out and "attacker@example.com" not in out and "sk-live" not in out
