"""Async adapter for the legacy system: session handling, retries with backoff, timeouts, XML -> JSON."""

from __future__ import annotations

import asyncio
import random
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any
from xml.etree.ElementTree import Element

import httpx
from defusedxml import ElementTree as SafeET
from mandate_common.domain import QuoteStatus

LEGACY_DT_FMT = "%Y%m%d%H%M%S"
RETRYABLE_HTTP = {502, 503, 504}
STATUS_NAME = {s.value: s.name for s in QuoteStatus}
STATUS_CODE = {s.name: s.value for s in QuoteStatus}


class LegacyError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retryable = retryable


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.strptime(value, LEGACY_DT_FMT).replace(tzinfo=UTC)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def quote_from_xml(el: Element, now: datetime | None = None) -> dict[str, Any]:
    """Translate a legacy <QT> element into clean JSON (margin included; masking happens later)."""
    now = now or datetime.now(UTC)
    pending = parse_dt(el.findtext("PND_SINCE_DT"))
    status_code = int(el.findtext("QT_STAT") or 0)
    out: dict[str, Any] = {
        "quote_id": el.findtext("QT_ID"),
        "customer_ref": el.findtext("CUST_REF"),
        "owner_id": el.findtext("OWNR_ID"),
        "region": el.findtext("RGN_CD"),
        "amount_usd": round(int(el.findtext("AMT_CENTS") or 0) / 100, 2),
        "amount_cents": int(el.findtext("AMT_CENTS") or 0),
        "currency": el.findtext("CCY_CD") or "USD",
        "status": STATUS_NAME.get(status_code, f"UNKNOWN_{status_code}"),
        "created_at": _iso(parse_dt(el.findtext("CRT_DT"))),
        "pending_since": _iso(pending),
        "days_pending": (now - pending).days if pending and status_code == QuoteStatus.PENDING_APPROVAL else None,
        "discount_pct": round(int(el.findtext("DISC_PCT_BP") or 0) / 100, 2),
        "margin_pct": round(int(el.findtext("MRGN_PCT_BP") or 0) / 100, 2),
        "margin_bp": int(el.findtext("MRGN_PCT_BP") or 0),
        "approver_id": el.findtext("APPR_ID") or None,
        "last_updated_by": el.findtext("LST_UPD_BY"),
    }
    notes = el.find("NOTES")
    if notes is not None:
        out["notes"] = [
            {
                "note_id": int(n.findtext("NOTE_ID") or 0),
                "text": n.findtext("NOTE_TXT") or "",
                "created_by": n.findtext("CRT_BY"),
                "created_at": _iso(parse_dt(n.findtext("CRT_DT"))),
            }
            for n in notes.findall("NOTE")
        ]
    return out


class LegacyClient:
    """One legacy session per on-behalf-of user; sessions refresh before expiry and after E401."""

    def __init__(
        self,
        base_url: str,
        client_id: str,
        client_secret: str,
        *,
        timeout: float = 5.0,
        max_attempts: int = 4,
        backoff_base: float = 0.15,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._client_id = client_id
        self._secret = client_secret
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._backoff = backoff_base
        self._http = http
        self._sessions: dict[str, tuple[str, float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.stats: Counter[str] = Counter()

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=self._timeout)
        return self._http

    async def _sleep_backoff(self, attempt: int) -> None:
        await asyncio.sleep(self._backoff * (2**attempt) + random.uniform(0, self._backoff))

    @staticmethod
    def _parse(content: bytes) -> Element:
        try:
            return SafeET.fromstring(content)
        except Exception as exc:  # malformed / hostile XML
            raise LegacyError("bad_response", "legacy system returned malformed XML") from exc

    async def _post_raw(self, path: str, data: dict[str, Any]) -> httpx.Response:
        return await self._client().post(f"{self._base}{path}", data=data, timeout=self._timeout)

    async def _login(self, act_as: str) -> str:
        last: Exception | None = None
        for attempt in range(self._max_attempts):
            try:
                resp = await self._post_raw(
                    "/api/v1/AUTH.LOGIN",
                    {"CLIENT_ID": self._client_id, "CLIENT_SECRET": self._secret, "ACT_AS": act_as},
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = exc
                self.stats["retry"] += 1
                await self._sleep_backoff(attempt)
                continue
            if resp.status_code in RETRYABLE_HTTP:
                self.stats["retry"] += 1
                await self._sleep_backoff(attempt)
                continue
            root = self._parse(resp.content)
            if root.findtext("RC") != "0":
                raise LegacyError("auth_failed", "legacy login failed")
            tok = root.findtext("SESS_TOK") or ""
            ttl = int(root.findtext("TTL") or 600)
            # Refresh 30 s before the legacy 10-minute expiry.
            self._sessions[act_as] = (tok, time.monotonic() + max(ttl - 30, 1))
            self.stats["login"] += 1
            return tok
        raise LegacyError("unavailable", "legacy system unavailable", retryable=True) from last

    async def _session(self, act_as: str) -> str:
        lock = self._locks.setdefault(act_as, asyncio.Lock())
        async with lock:
            cached = self._sessions.get(act_as)
            if cached and cached[1] > time.monotonic():
                return cached[0]
            return await self._login(act_as)

    async def call(
        self,
        method: str,
        op: str,
        act_as: str,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> Element:
        relogged = False
        attempt = 0
        while attempt < self._max_attempts:
            tok = await self._session(act_as)
            try:
                resp = await self._client().request(
                    method,
                    f"{self._base}/api/v1/{op}",
                    params=params,
                    data=data,
                    headers={"X-Sess-Tok": tok},
                    timeout=self._timeout,
                )
            except (httpx.TimeoutException, httpx.TransportError):
                self.stats["retry"] += 1
                await self._sleep_backoff(attempt)
                attempt += 1
                continue
            if resp.status_code in RETRYABLE_HTTP:
                self.stats["retry"] += 1
                await self._sleep_backoff(attempt)
                attempt += 1
                continue
            if resp.status_code >= 400:
                raise LegacyError("http_error", f"legacy system returned HTTP {resp.status_code}")
            root = self._parse(resp.content)
            rc = root.findtext("RC")
            if rc == "0":
                return root
            if rc == "E401" and not relogged:
                # Legacy quirk: session expiry is an HTTP 200 with RC=E401. Re-login once and retry.
                self._sessions.pop(act_as, None)
                self.stats["session_refresh"] += 1
                relogged = True
                continue
            if rc == "E404":
                raise LegacyError("not_found", root.findtext("MSG") or "not found")
            raise LegacyError("legacy_error", f"{rc} {root.findtext('MSG') or ''}".strip())
        raise LegacyError("unavailable", "legacy system unavailable after retries", retryable=True)

    # ------------------------------------------------------------------ typed operations

    async def list_quotes(self, act_as: str, status: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"OFFSET": 0, "MAX": 50}
        if status:
            params["QT_STAT"] = STATUS_CODE[status]
        out: list[dict[str, Any]] = []
        now = datetime.now(UTC)
        while True:
            root = await self.call("GET", "QT.LIST", act_as, params=params)
            out += [quote_from_xml(q, now) for q in root.findall("QTS/QT")]
            nxt = int(root.findtext("NXT_OFFSET") or -1)
            if nxt < 0:
                return out
            params["OFFSET"] = nxt

    async def get_quote(self, act_as: str, quote_id: str) -> dict[str, Any]:
        root = await self.call("GET", "QT.GET", act_as, params={"QT_ID": quote_id})
        el = root.find("QT")
        if el is None:
            raise LegacyError("bad_response", "missing QT element")
        return quote_from_xml(el)

    async def get_customer(self, act_as: str, cust_ref: str) -> dict[str, Any]:
        root = await self.call("GET", "CUST.GET", act_as, params={"CUST_REF": cust_ref})
        return {
            "customer_ref": root.findtext("CUST/CUST_REF"),
            "name": root.findtext("CUST/CUST_NM"),
            "region": root.findtext("CUST/RGN_CD"),
            "contact_name": root.findtext("CUST/CNTCT_NM"),
            "contact_email": root.findtext("CUST/CNTCT_EMAIL"),
        }

    async def get_approval_status(self, act_as: str, quote_id: str) -> dict[str, Any]:
        root = await self.call("GET", "APPR.STAT", act_as, params={"QT_ID": quote_id})
        pending = parse_dt(root.findtext("APPR/PND_SINCE_DT"))
        code = int(root.findtext("APPR/QT_STAT") or 0)
        return {
            "quote_id": root.findtext("APPR/QT_ID"),
            "status": STATUS_NAME.get(code, str(code)),
            "approver_id": root.findtext("APPR/APPR_ID") or None,
            "pending_since": _iso(pending),
            "days_pending": (datetime.now(UTC) - pending).days if pending else None,
            "region": root.findtext("APPR/RGN_CD"),
            "owner_id": root.findtext("APPR/OWNR_ID"),
        }

    async def get_rules(self, act_as: str) -> list[dict[str, Any]]:
        root = await self.call("GET", "APPR.RULES", act_as)

        def num(el: Element, tag: str) -> int | None:
            v = el.findtext(tag)
            return int(v) if v else None

        return [
            {
                "rule_id": r.findtext("RULE_ID"),
                "description": r.findtext("RULE_DESC"),
                "max_amount_usd": (num(r, "MAX_AMT_CENTS") or 0) / 100 if num(r, "MAX_AMT_CENTS") else None,
                "max_discount_pct": (num(r, "MAX_DISC_BP") or 0) / 100 if num(r, "MAX_DISC_BP") else None,
                "min_margin_pct": (num(r, "MIN_MRGN_BP") or 0) / 100 if num(r, "MIN_MRGN_BP") else None,
                "approver_role": r.findtext("APPR_ROLE_CD"),
            }
            for r in root.findall("RULES/RULE")
        ]

    async def write(self, op: str, act_as: str, data: dict[str, Any], idem_key: str) -> dict[str, str]:
        root = await self.call("POST", op, act_as, data={**data, "IDEM_KEY": idem_key})
        return {child.tag: child.text or "" for child in root if child.tag != "RC"}
