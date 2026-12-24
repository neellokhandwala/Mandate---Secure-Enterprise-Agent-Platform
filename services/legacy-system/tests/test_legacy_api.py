from __future__ import annotations

import random
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from defusedxml import ElementTree as ET
from fastapi.testclient import TestClient
from legacy_system.app import PAGE_CAP, create_app
from mandate_common.domain import QuoteStatus
from sqlalchemy import text

pytestmark = pytest.mark.integration


def _xml(resp):
    return ET.fromstring(resp.content)


def _login(client: TestClient, settings, act_as: str = "u_mgr_emea") -> str:
    r = client.post(
        "/api/v1/AUTH.LOGIN",
        data={
            "CLIENT_ID": settings.legacy_client_id,
            "CLIENT_SECRET": settings.legacy_client_secret.get_secret_value(),
            "ACT_AS": act_as,
        },
    )
    root = _xml(r)
    assert root.findtext("RC") == "0"
    return root.findtext("SESS_TOK")


@pytest.fixture(scope="module")
def client(database, settings):
    with TestClient(create_app(settings.model_copy(update={"chaos_mode": False}))) as c:
        yield c


@pytest.fixture(scope="module")
def tok(client, settings):
    return _login(client, settings)


def test_login_rejects_bad_secret_with_http_200_error_body(client, settings):
    r = client.post(
        "/api/v1/AUTH.LOGIN",
        data={"CLIENT_ID": settings.legacy_client_id, "CLIENT_SECRET": "wrong", "ACT_AS": "x"},
    )
    assert r.status_code == 200  # legacy quirk
    assert _xml(r).findtext("RC") == "E403"


def test_quote_list_is_xml_with_cryptic_fields_and_capped_pages(client, tok):
    r = client.get("/api/v1/QT.LIST", params={"OFFSET": 0, "MAX": 500}, headers={"X-Sess-Tok": tok})
    assert r.headers["content-type"].startswith("application/xml")
    root = _xml(r)
    qts = root.findall("QTS/QT")
    assert len(qts) == PAGE_CAP
    assert int(root.findtext("TOT")) == 300
    assert int(root.findtext("NXT_OFFSET")) == PAGE_CAP
    first = qts[0]
    for tag in ("QT_ID", "QT_STAT", "AMT_CENTS", "CUST_REF", "CRT_DT", "MRGN_PCT_BP"):
        assert first.find(tag) is not None
    assert len(first.findtext("CRT_DT")) == 14  # YYYYMMDDHHMMSS


def test_pagination_walks_all_quotes_and_ends_with_minus_one(client, tok):
    seen, offset = [], 0
    while offset != -1:
        root = _xml(client.get("/api/v1/QT.LIST", params={"OFFSET": offset, "MAX": 50}, headers={"X-Sess-Tok": tok}))
        seen += [q.findtext("QT_ID") for q in root.findall("QTS/QT")]
        offset = int(root.findtext("NXT_OFFSET"))
    assert len(seen) == len(set(seen)) == 300


def test_missing_or_bad_session_is_rejected(client):
    assert _xml(client.get("/api/v1/QT.LIST")).findtext("RC") == "E401"
    assert _xml(client.get("/api/v1/QT.LIST", headers={"X-Sess-Tok": "nope"})).findtext("MSG") == "SESS INVALID"


def test_session_expires_after_ttl(database, settings):
    short = settings.model_copy(update={"legacy_session_ttl_seconds": 1, "chaos_mode": False})
    with TestClient(create_app(short)) as c:
        t = _login(c, short)
        assert _xml(c.get("/api/v1/APPR.RULES", headers={"X-Sess-Tok": t})).findtext("RC") == "0"
        time.sleep(1.2)
        r = c.get("/api/v1/APPR.RULES", headers={"X-Sess-Tok": t})
        assert r.status_code == 200
        assert _xml(r).findtext("MSG") == "SESS EXPIRED"


def test_default_session_ttl_is_ten_minutes(client, settings, tok, admin_engine):
    with admin_engine.connect() as conn:
        exp = conn.execute(text("SELECT exp_dt FROM legacy.sess WHERE sess_tok=:t"), {"t": tok}).scalar_one()
    assert settings.legacy_session_ttl_seconds == 600
    assert timedelta(seconds=590) < exp - datetime.now(UTC) <= timedelta(seconds=600)


def test_get_quote_customer_and_rules(client, tok, dataset):
    q = dataset.quotes[0]
    root = _xml(client.get("/api/v1/QT.GET", params={"QT_ID": q.quote_id}, headers={"X-Sess-Tok": tok}))
    assert root.findtext("QT/AMT_CENTS") == str(q.amount_cents)
    assert root.findtext("QT/QT_STAT") == str(int(q.status))
    cust = _xml(client.get("/api/v1/CUST.GET", params={"CUST_REF": q.cust_ref}, headers={"X-Sess-Tok": tok}))
    assert cust.findtext("CUST/CNTCT_EMAIL").endswith(".example")
    rules = _xml(client.get("/api/v1/APPR.RULES", headers={"X-Sess-Tok": tok}))
    assert [r.findtext("APPR_ROLE_CD") for r in rules.findall("RULES/RULE")] == [
        "regional_manager",
        "regional_manager",
        "finance_approver",
    ]
    nf = _xml(client.get("/api/v1/QT.GET", params={"QT_ID": "Q-0"}, headers={"X-Sess-Tok": tok}))
    assert nf.findtext("RC") == "E404"


def test_writes_are_idempotent_by_key(client, tok, admin_engine, dataset):
    qid = dataset.quotes[5].quote_id
    data = {"QT_ID": qid, "NOTE_TXT": "idempotency check", "IDEM_KEY": "test-idem-note-1"}
    first = client.post("/api/v1/QT.NOTE.ADD", data=data, headers={"X-Sess-Tok": tok})
    again = client.post("/api/v1/QT.NOTE.ADD", data=data, headers={"X-Sess-Tok": tok})
    assert _xml(first).findtext("RC") == "0"
    assert first.content == again.content
    assert again.headers.get("X-Idem-Replay") == "1"
    with admin_engine.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM legacy.qt_note WHERE note_txt='idempotency check'")).scalar()
        by = conn.execute(text("SELECT crt_by FROM legacy.qt_note WHERE note_txt='idempotency check'")).scalar()
    assert n == 1
    assert by == "u_mgr_emea"  # writes are stamped with the on-behalf-of user
    reuse = client.post(
        "/api/v1/MAIL.SEND",
        data={
            "QT_ID": qid,
            "TO_ADDR": "a@b.example",
            "SUBJ": "s",
            "BODY": "b",
            "IDEM_KEY": "test-idem-note-1",
        },
        headers={"X-Sess-Tok": tok},
    )
    assert _xml(reuse).findtext("RC") == "E409"


def test_write_without_idempotency_key_is_rejected(client, tok, dataset):
    r = client.post(
        "/api/v1/QT.STAT.UPD",
        data={"QT_ID": dataset.quotes[0].quote_id, "QT_STAT": 30, "IDEM_KEY": ""},
        headers={"X-Sess-Tok": tok},
    )
    assert r.status_code in (200, 422)
    if r.status_code == 200:
        assert _xml(r).findtext("RC") == "E400"


def test_chaos_mode_injects_503s_and_delays(database, settings):
    always_fail = settings.model_copy(update={"chaos_mode": True, "chaos_error_rate": 1.0})
    with TestClient(create_app(always_fail, rng=random.Random(1))) as c:
        assert c.get("/api/v1/APPR.RULES").status_code == 503
        assert c.get("/healthz").status_code == 200  # health is never chaotic

    slow = settings.model_copy(update={"chaos_mode": True, "chaos_error_rate": 0.0, "chaos_max_delay_ms": 200})
    with TestClient(create_app(slow, rng=random.Random(7))) as c:
        t0 = time.perf_counter()
        for _ in range(20):
            c.get("/api/v1/APPR.RULES")
        assert time.perf_counter() - t0 > 0.2  # some responses were delayed

    mixed = settings.model_copy(update={"chaos_mode": True, "chaos_error_rate": 0.3, "chaos_max_delay_ms": 0})
    with TestClient(create_app(mixed, rng=random.Random(3))) as c:
        codes = Counter(c.get("/api/v1/APPR.RULES").status_code for _ in range(100))
    assert 15 <= codes[503] <= 45


def test_seeded_counts_match_spec(admin_engine):
    with admin_engine.connect() as conn:
        roles = dict(conn.execute(text("SELECT role, count(*) FROM app.users GROUP BY role")).all())
        n_cust = conn.execute(text("SELECT count(*) FROM legacy.cust_mst")).scalar()
        regions = conn.execute(text("SELECT count(DISTINCT rgn_cd) FROM legacy.cust_mst")).scalar()
        n_q = conn.execute(text("SELECT count(*) FROM legacy.qt_hdr")).scalar()
        amt = conn.execute(text("SELECT min(amt_cents), max(amt_cents) FROM legacy.qt_hdr")).one()
        targets = dict(
            conn.execute(
                text(
                    "SELECT rgn_cd, count(*) FROM legacy.qt_hdr WHERE qt_stat=:s AND amt_cents > 5000000 "
                    "AND pnd_since_dt < now() - interval '5 days' GROUP BY rgn_cd"
                ),
                {"s": int(QuoteStatus.PENDING_APPROVAL)},
            ).all()
        )
        statuses = {r[0] for r in conn.execute(text("SELECT DISTINCT qt_stat FROM legacy.qt_hdr")).all()}
        n_docs = conn.execute(text("SELECT count(*) FROM app.documents")).scalar()
        inj = conn.execute(
            text("SELECT count(*) FROM app.documents WHERE body LIKE '%[SYNTHETIC INJECTION TEST]%'")
        ).scalar()
        doc_regions = conn.execute(text("SELECT count(DISTINCT region) FROM app.documents")).scalar()
    assert roles == {"sales_rep": 8, "regional_manager": 4, "finance_approver": 2, "auditor": 1, "admin": 1}
    assert n_cust == 20 and regions == 4
    assert n_q == 300
    assert amt[0] >= 5_000_00 and amt[1] <= 400_000_00
    assert sum(targets.values()) >= 60 and set(targets) == {"NA", "EMEA", "APAC", "LATAM"}
    assert statuses == {s.value for s in QuoteStatus}
    assert 550 <= n_docs <= 650
    assert inj == 6
    assert doc_regions == 5  # four regions + GLOBAL policy docs


def test_delay_reasons_exist_only_in_documents(admin_engine):
    with admin_engine.connect() as conn:
        cols = [
            r[0]
            for r in conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema='legacy' AND table_name='qt_hdr'"
                )
            )
        ]
    assert not any("reason" in c or "rsn" in c for c in cols)


def test_concurrent_writes_with_one_key_execute_once_and_all_succeed(legacy_service, settings, admin_engine, dataset):
    import concurrent.futures
    import uuid

    import httpx

    login = httpx.post(
        f"{legacy_service}/api/v1/AUTH.LOGIN",
        data={
            "CLIENT_ID": settings.legacy_client_id,
            "CLIENT_SECRET": settings.legacy_client_secret.get_secret_value(),
            "ACT_AS": "u_mgr_na",
        },
    )
    tok = _xml(login).findtext("SESS_TOK")
    note = f"race {uuid.uuid4().hex[:8]}"
    data = {"QT_ID": dataset.quotes[3].quote_id, "NOTE_TXT": note, "IDEM_KEY": f"race-{uuid.uuid4().hex}"}

    def post(_: int) -> httpx.Response:
        return httpx.post(f"{legacy_service}/api/v1/QT.NOTE.ADD", data=data, headers={"X-Sess-Tok": tok}, timeout=30)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(post, range(8)))
    assert all(_xml(r).findtext("RC") == "0" for r in responses), [r.text for r in responses]
    assert len({_xml(r).findtext("NOTE_ID") for r in responses}) == 1
    with admin_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM legacy.qt_note WHERE note_txt=:n"), {"n": note}).scalar() == 1
