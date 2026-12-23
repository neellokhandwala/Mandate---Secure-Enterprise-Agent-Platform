"""Deterministic tests for retries, backoff, timeouts and session refresh (no network)."""

from __future__ import annotations

import httpx
import pytest
from mcp_server.legacy_client import LegacyClient, LegacyError, quote_from_xml

OK_LOGIN = b"<RESP><RC>0</RC><SESS_TOK>tok{n}</SESS_TOK><TTL>600</TTL></RESP>"
RULES = (
    b"<RESP><RC>0</RC><RULES><RULE><RULE_ID>R1</RULE_ID><RULE_DESC>d</RULE_DESC><MAX_AMT_CENTS>2500000</MAX_AMT_CENTS>"
    b"<MAX_DISC_BP>1000</MAX_DISC_BP><MIN_MRGN_BP>2000</MIN_MRGN_BP><APPR_ROLE_CD>regional_manager</APPR_ROLE_CD>"
    b"</RULE></RULES></RESP>"
)


def make_client(handler, max_attempts: int = 4) -> LegacyClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LegacyClient("http://legacy", "cid", "secret", max_attempts=max_attempts, backoff_base=0.001, http=http)


class Script:
    """Replays a list of responses for non-login calls; logins always succeed."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.logins = 0
        self.calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("AUTH.LOGIN"):
            self.logins += 1
            return httpx.Response(200, content=OK_LOGIN.replace(b"{n}", str(self.logins).encode()))
        self.calls += 1
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body = item
        return httpx.Response(status, content=body)


async def test_retries_503_then_succeeds():
    script = Script([(503, b"SVC UNAVAIL"), (503, b"SVC UNAVAIL"), (200, RULES)])
    c = make_client(script)
    rules = await c.get_rules("u_fin_1")
    assert rules[0]["approver_role"] == "regional_manager"
    assert rules[0]["max_amount_usd"] == 25000
    assert c.stats["retry"] == 2


async def test_timeouts_are_retried():
    script = Script([httpx.ReadTimeout("slow"), (200, RULES)])
    c = make_client(script)
    assert await c.get_rules("u_fin_1")
    assert c.stats["retry"] == 1


async def test_gives_up_with_structured_error_after_max_attempts():
    script = Script([(503, b"x")] * 3)
    c = make_client(script, max_attempts=3)
    with pytest.raises(LegacyError) as ei:
        await c.get_rules("u_fin_1")
    assert ei.value.code == "unavailable" and ei.value.retryable


async def test_expired_session_http_200_e401_triggers_one_relogin():
    expired = (200, b"<RESP><RC>E401</RC><MSG>SESS EXPIRED</MSG></RESP>")
    script = Script([expired, (200, RULES)])
    c = make_client(script)
    assert await c.get_rules("u_fin_1")
    assert script.logins == 2 and c.stats["session_refresh"] == 1


async def test_persistent_e401_does_not_loop_forever():
    expired = (200, b"<RESP><RC>E401</RC><MSG>SESS EXPIRED</MSG></RESP>")
    script = Script([expired, expired])
    c = make_client(script)
    with pytest.raises(LegacyError):
        await c.get_rules("u_fin_1")
    assert script.logins == 2


async def test_sessions_are_per_user_and_reused():
    script = Script([(200, RULES)] * 4)
    c = make_client(script)
    await c.get_rules("u_a")
    await c.get_rules("u_a")
    await c.get_rules("u_b")
    assert script.logins == 2


async def test_malformed_and_hostile_xml_rejected():
    bomb = b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><RESP>&b;</RESP>'
    c = make_client(Script([(200, bomb)]))
    with pytest.raises(LegacyError) as ei:
        await c.get_rules("u")
    assert ei.value.code == "bad_response"
    c2 = make_client(Script([(200, b"<RESP><RC>0</RC")]))
    with pytest.raises(LegacyError):
        await c2.get_rules("u")


async def test_not_found_maps_to_not_found_code():
    c = make_client(Script([(200, b"<RESP><RC>E404</RC><MSG>QT NOT FND</MSG></RESP>")]))
    with pytest.raises(LegacyError) as ei:
        await c.get_quote("u", "Q-99999")
    assert ei.value.code == "not_found"


def test_quote_translation_to_clean_json():
    from defusedxml import ElementTree as ET

    el = ET.fromstring(
        "<QT><QT_ID>Q-10001</QT_ID><CUST_REF>C001</CUST_REF><OWNR_ID>u_rep_na_1</OWNR_ID><RGN_CD>NA</RGN_CD>"
        "<AMT_CENTS>12345678</AMT_CENTS><CCY_CD>USD</CCY_CD><QT_STAT>20</QT_STAT><CRT_DT>20260101000000</CRT_DT>"
        "<PND_SINCE_DT>20260105000000</PND_SINCE_DT><DISC_PCT_BP>1250</DISC_PCT_BP><MRGN_PCT_BP>1875</MRGN_PCT_BP>"
        "<APPR_ID>u_fin_1</APPR_ID></QT>"
    )
    q = quote_from_xml(el)
    assert q["amount_usd"] == 123456.78 and q["status"] == "PENDING_APPROVAL"
    assert q["discount_pct"] == 12.5 and q["margin_pct"] == 18.75
    assert q["pending_since"].startswith("2026-01-05") and q["days_pending"] >= 0
