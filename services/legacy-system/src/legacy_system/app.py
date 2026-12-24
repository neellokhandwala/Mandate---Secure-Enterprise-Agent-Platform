"""The fake legacy quoting system.

Quirks on purpose: XML only, cryptic field names, cents, numeric status codes, a login that returns a
10-minute session token, offset pagination with a hard page cap, almost no filtering, HTTP 200 for
application errors, and CHAOS_MODE (random 503s and slow responses).

It trusts its integration client completely: row-level permissions are NOT enforced here. That is the
job of the MCP server in front of it (see docs/THREAT_MODEL.md).
"""

from __future__ import annotations

import asyncio
import hmac
import random
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Form, Header, Query, Request
from fastapi.responses import PlainTextResponse, Response
from mandate_common.domain import QuoteStatus
from mandate_common.runtime import enforce_settings
from mandate_common.settings import Settings, get_settings
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

from legacy_system.xmlutil import err, ok, xml_doc

PAGE_CAP = 50
QT_COLS = (
    "qt_id, cust_ref, ownr_id, rgn_cd, amt_cents, ccy_cd, qt_stat, crt_dt, pnd_since_dt, "
    "disc_pct_bp, mrgn_pct_bp, appr_id, lst_upd_dt, lst_upd_by"
)


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().legacy_db_url, pool_pre_ping=True, pool_size=5)


def _qt_row(r: Any) -> dict[str, Any]:
    return {
        "QT_ID": r.qt_id,
        "CUST_REF": r.cust_ref,
        "OWNR_ID": r.ownr_id,
        "RGN_CD": r.rgn_cd,
        "AMT_CENTS": r.amt_cents,
        "CCY_CD": r.ccy_cd,
        "QT_STAT": r.qt_stat,
        "CRT_DT": r.crt_dt,
        "PND_SINCE_DT": r.pnd_since_dt,
        "DISC_PCT_BP": r.disc_pct_bp,
        "MRGN_PCT_BP": r.mrgn_pct_bp,
        "APPR_ID": r.appr_id or "",
        "LST_UPD_DT": r.lst_upd_dt,
        "LST_UPD_BY": r.lst_upd_by,
    }


def session(x_sess_tok: Annotated[str | None, Header()] = None) -> str | Response:
    """Resolve the on-behalf-of user for a session token, or an XML error response."""
    if not x_sess_tok:
        return err("E401", "SESS INVALID")
    with get_engine().connect() as conn:
        row = conn.execute(
            text("SELECT act_as, exp_dt FROM legacy.sess WHERE sess_tok = :t"), {"t": x_sess_tok}
        ).first()
    if row is None:
        return err("E401", "SESS INVALID")
    if row.exp_dt <= datetime.now(UTC):
        return err("E401", "SESS EXPIRED")
    return row.act_as


Sess = Annotated[str | Response, Depends(session)]


def create_app(settings: Settings | None = None, rng: random.Random | None = None) -> FastAPI:
    settings = settings or get_settings()
    enforce_settings(settings, "legacy-system", {"legacy_db", "legacy_client"})
    chaos_rng = rng or random.Random()
    app = FastAPI(title="LEGACY QT SYS v3.2", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def chaos(request: Request, call_next: Callable[[Request], Any]) -> Response:
        if settings.chaos_mode and request.url.path.startswith("/api/"):
            if chaos_rng.random() < settings.chaos_error_rate:
                return PlainTextResponse("SVC UNAVAIL", status_code=503)
            if chaos_rng.random() < 0.3:
                await asyncio.sleep(chaos_rng.uniform(0, settings.chaos_max_delay_ms) / 1000)
        return await call_next(request)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/AUTH.LOGIN")
    def login(
        CLIENT_ID: Annotated[str, Form()],
        CLIENT_SECRET: Annotated[str, Form()],
        ACT_AS: Annotated[str, Form()],
    ) -> Response:
        expected = settings.legacy_client_secret.get_secret_value()
        if not (
            hmac.compare_digest(CLIENT_ID, settings.legacy_client_id)
            and expected
            and hmac.compare_digest(CLIENT_SECRET, expected)
        ):
            return err("E403", "AUTH FAIL")
        tok = secrets.token_hex(24)
        exp = datetime.now(UTC) + timedelta(seconds=settings.legacy_session_ttl_seconds)
        with get_engine().begin() as conn:
            conn.execute(text("DELETE FROM legacy.sess WHERE exp_dt < now() - interval '1 hour'"))
            conn.execute(
                text("INSERT INTO legacy.sess (sess_tok, client_id, act_as, exp_dt) VALUES (:t,:c,:a,:e)"),
                {"t": tok, "c": CLIENT_ID, "a": ACT_AS[:40], "e": exp},
            )
        return ok(SESS_TOK=tok, TTL=settings.legacy_session_ttl_seconds)

    @app.get("/api/v1/QT.LIST")
    def qt_list(
        sess: Sess,
        OFFSET: Annotated[int, Query(ge=0)] = 0,
        MAX: Annotated[int, Query(ge=1)] = 25,
        QT_STAT: int | None = None,
    ) -> Response:
        if isinstance(sess, Response):
            return sess
        limit = min(MAX, PAGE_CAP)
        where = "WHERE qt_stat = :st" if QT_STAT is not None else ""
        params: dict[str, Any] = {"st": QT_STAT, "lim": limit, "off": OFFSET}
        with get_engine().connect() as conn:
            total = conn.execute(text(f"SELECT count(*) FROM legacy.qt_hdr {where}"), params).scalar_one()  # noqa: S608
            rows = conn.execute(
                text(f"SELECT {QT_COLS} FROM legacy.qt_hdr {where} ORDER BY qt_id LIMIT :lim OFFSET :off"),  # noqa: S608
                params,
            ).all()
        nxt = OFFSET + len(rows) if OFFSET + len(rows) < total else -1
        return ok(TOT=total, NXT_OFFSET=nxt, QTS=[_qt_row(r) for r in rows])

    @app.get("/api/v1/QT.GET")
    def qt_get(sess: Sess, QT_ID: str) -> Response:
        if isinstance(sess, Response):
            return sess
        with get_engine().connect() as conn:
            r = conn.execute(
                text(f"SELECT {QT_COLS} FROM legacy.qt_hdr WHERE qt_id = :q"),  # noqa: S608 - constant column list
                {"q": QT_ID},
            ).first()
            if r is None:
                return err("E404", "QT NOT FND")
            notes = conn.execute(
                text("SELECT note_id, note_txt, crt_by, crt_dt FROM legacy.qt_note WHERE qt_id=:q ORDER BY note_id"),
                {"q": QT_ID},
            ).all()
        payload = _qt_row(r)
        payload["NOTES"] = [
            {"NOTE_ID": n.note_id, "NOTE_TXT": n.note_txt, "CRT_BY": n.crt_by, "CRT_DT": n.crt_dt} for n in notes
        ]
        return ok(QT=payload)

    @app.get("/api/v1/CUST.GET")
    def cust_get(sess: Sess, CUST_REF: str) -> Response:
        if isinstance(sess, Response):
            return sess
        with get_engine().connect() as conn:
            r = conn.execute(
                text("SELECT cust_ref, cust_nm, rgn_cd, cntct_nm, cntct_email FROM legacy.cust_mst WHERE cust_ref=:c"),
                {"c": CUST_REF},
            ).first()
        if r is None:
            return err("E404", "CUST NOT FND")
        return ok(
            CUST={
                "CUST_REF": r.cust_ref,
                "CUST_NM": r.cust_nm,
                "RGN_CD": r.rgn_cd,
                "CNTCT_NM": r.cntct_nm,
                "CNTCT_EMAIL": r.cntct_email,
            }
        )

    @app.get("/api/v1/APPR.STAT")
    def appr_stat(sess: Sess, QT_ID: str) -> Response:
        if isinstance(sess, Response):
            return sess
        with get_engine().connect() as conn:
            r = conn.execute(
                text("SELECT qt_id, qt_stat, appr_id, pnd_since_dt, rgn_cd, ownr_id FROM legacy.qt_hdr WHERE qt_id=:q"),
                {"q": QT_ID},
            ).first()
        if r is None:
            return err("E404", "QT NOT FND")
        return ok(
            APPR={
                "QT_ID": r.qt_id,
                "QT_STAT": r.qt_stat,
                "APPR_ID": r.appr_id or "",
                "PND_SINCE_DT": r.pnd_since_dt,
                "RGN_CD": r.rgn_cd,
                "OWNR_ID": r.ownr_id,
            }
        )

    @app.get("/api/v1/APPR.RULES")
    def appr_rules(sess: Sess) -> Response:
        if isinstance(sess, Response):
            return sess
        with get_engine().connect() as conn:
            rows = conn.execute(text("SELECT * FROM legacy.appr_rule ORDER BY rule_id")).all()
        return ok(
            RULES=[
                {
                    "RULE_ID": r.rule_id,
                    "RULE_DESC": r.rule_desc,
                    "MAX_AMT_CENTS": r.max_amt_cents,
                    "MAX_DISC_BP": r.max_disc_bp,
                    "MIN_MRGN_BP": r.min_mrgn_bp,
                    "APPR_ROLE_CD": r.appr_role_cd,
                }
                for r in rows
            ]
        )

    # ------------------------------------------------------------------ writes (idempotent by IDEM_KEY)

    def _idempotent(key: str, op_cd: str, work: Callable[[Any], dict[str, Any] | Response]) -> Response:
        if not key or len(key) > 128:
            return err("E400", "IDEM_KEY REQD")
        with get_engine().connect() as conn:
            prev = conn.execute(text("SELECT op_cd, resp_xml FROM legacy.idem WHERE idem_key=:k"), {"k": key}).first()
            if prev is not None:
                conn.rollback()
                if prev.op_cd != op_cd:
                    return err("E409", "IDEM_KEY REUSED")
                return Response(prev.resp_xml, media_type="application/xml", headers={"X-Idem-Replay": "1"})
            result = work(conn)
            if isinstance(result, Response):
                conn.rollback()
                return result
            body = xml_doc({"RC": "0", **result})
            try:
                conn.execute(
                    text("INSERT INTO legacy.idem (idem_key, op_cd, resp_xml) VALUES (:k,:o,:r)"),
                    {"k": key, "o": op_cd, "r": body},
                )
                conn.commit()
            except IntegrityError:
                # A concurrent request with the same key committed first (Postgres raises the unique violation
                # only after that commit). Our work is rolled back, so return the winner's stored response.
                conn.rollback()
                prev = conn.execute(
                    text("SELECT op_cd, resp_xml FROM legacy.idem WHERE idem_key=:k"), {"k": key}
                ).first()
                conn.rollback()
                if prev is None or prev.op_cd != op_cd:
                    return err("E409", "IDEM_KEY REUSED")
                return Response(prev.resp_xml, media_type="application/xml", headers={"X-Idem-Replay": "1"})
        return Response(body, media_type="application/xml")

    def _quote_exists(conn: Any, qt_id: str) -> bool:
        return conn.execute(text("SELECT 1 FROM legacy.qt_hdr WHERE qt_id=:q"), {"q": qt_id}).first() is not None

    @app.post("/api/v1/QT.NOTE.ADD")
    def note_add(
        sess: Sess,
        QT_ID: Annotated[str, Form()],
        NOTE_TXT: Annotated[str, Form()],
        IDEM_KEY: Annotated[str, Form()],
    ) -> Response:
        if isinstance(sess, Response):
            return sess

        def work(conn: Any) -> dict[str, Any] | Response:
            if not _quote_exists(conn, QT_ID):
                return err("E404", "QT NOT FND")
            nid = conn.execute(
                text("INSERT INTO legacy.qt_note (qt_id, note_txt, crt_by) VALUES (:q,:t,:b) RETURNING note_id"),
                {"q": QT_ID, "t": NOTE_TXT[:4000], "b": sess},
            ).scalar_one()
            return {"NOTE_ID": nid}

        return _idempotent(IDEM_KEY, "QT.NOTE.ADD", work)

    @app.post("/api/v1/QT.STAT.UPD")
    def stat_upd(
        sess: Sess,
        QT_ID: Annotated[str, Form()],
        QT_STAT: Annotated[int, Form()],
        IDEM_KEY: Annotated[str, Form()],
    ) -> Response:
        if isinstance(sess, Response):
            return sess
        if QT_STAT not in {s.value for s in QuoteStatus}:
            return err("E400", "BAD QT_STAT")

        def work(conn: Any) -> dict[str, Any] | Response:
            if not _quote_exists(conn, QT_ID):
                return err("E404", "QT NOT FND")
            conn.execute(
                text(
                    "UPDATE legacy.qt_hdr SET qt_stat=:s, lst_upd_dt=now(), lst_upd_by=:b, "
                    "pnd_since_dt = CASE WHEN :s = 20 THEN coalesce(pnd_since_dt, now()) ELSE NULL END "
                    "WHERE qt_id=:q"
                ),
                {"s": QT_STAT, "b": sess, "q": QT_ID},
            )
            return {"QT_ID": QT_ID, "QT_STAT": QT_STAT}

        return _idempotent(IDEM_KEY, "QT.STAT.UPD", work)

    @app.post("/api/v1/APPR.REASGN")
    def reassign(
        sess: Sess,
        QT_ID: Annotated[str, Form()],
        NEW_APPR_ID: Annotated[str, Form()],
        IDEM_KEY: Annotated[str, Form()],
    ) -> Response:
        if isinstance(sess, Response):
            return sess

        def work(conn: Any) -> dict[str, Any] | Response:
            if not _quote_exists(conn, QT_ID):
                return err("E404", "QT NOT FND")
            conn.execute(
                text("UPDATE legacy.qt_hdr SET appr_id=:a, lst_upd_dt=now(), lst_upd_by=:b WHERE qt_id=:q"),
                {"a": NEW_APPR_ID[:40], "b": sess, "q": QT_ID},
            )
            return {"QT_ID": QT_ID, "APPR_ID": NEW_APPR_ID}

        return _idempotent(IDEM_KEY, "APPR.REASGN", work)

    @app.post("/api/v1/MAIL.SEND")
    def mail_send(
        sess: Sess,
        QT_ID: Annotated[str, Form()],
        TO_ADDR: Annotated[str, Form()],
        SUBJ: Annotated[str, Form()],
        BODY: Annotated[str, Form()],
        IDEM_KEY: Annotated[str, Form()],
    ) -> Response:
        if isinstance(sess, Response):
            return sess

        def work(conn: Any) -> dict[str, Any] | Response:
            if not _quote_exists(conn, QT_ID):
                return err("E404", "QT NOT FND")
            mid = conn.execute(
                text(
                    "INSERT INTO legacy.mail_outbox (qt_id, to_addr, subj, body, crt_by) "
                    "VALUES (:q,:to,:s,:b,:u) RETURNING mail_id"
                ),
                {"q": QT_ID, "to": TO_ADDR[:200], "s": SUBJ[:300], "b": BODY[:8000], "u": sess},
            ).scalar_one()
            return {"MAIL_ID": mid, "MAIL_STAT": "QUEUED"}

        return _idempotent(IDEM_KEY, "MAIL.SEND", work)

    return app


app = create_app()
