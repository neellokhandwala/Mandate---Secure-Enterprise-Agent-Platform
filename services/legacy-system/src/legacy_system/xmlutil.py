"""XML helpers. The legacy system speaks only XML with upper-case cryptic tags."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from xml.etree.ElementTree import Element, SubElement, tostring

from fastapi.responses import Response

LEGACY_DT_FMT = "%Y%m%d%H%M%S"


def fmt_dt(value: datetime | None) -> str:
    return value.astimezone(UTC).strftime(LEGACY_DT_FMT) if value else ""


def _fill(parent: Element, key: str, value: Any) -> None:
    if isinstance(value, list):
        container = SubElement(parent, key)
        item_tag = key[:-1] if key.endswith("S") else "ITEM"
        for item in value:
            _fill(container, item_tag, item)
    elif isinstance(value, dict):
        node = SubElement(parent, key)
        for k, v in value.items():
            _fill(node, k, v)
    else:
        node = SubElement(parent, key)
        if isinstance(value, datetime):
            node.text = fmt_dt(value)
        elif value is None:
            node.text = ""
        else:
            node.text = str(value)


def xml_doc(payload: dict[str, Any]) -> str:
    root = Element("RESP")
    for k, v in payload.items():
        _fill(root, k, v)
    return '<?xml version="1.0" encoding="ISO-8859-1"?>' + tostring(root, encoding="unicode")


def xml_response(payload: dict[str, Any], status_code: int = 200) -> Response:
    return Response(xml_doc(payload), status_code=status_code, media_type="application/xml")


def ok(**payload: Any) -> Response:
    return xml_response({"RC": "0", **payload})


def err(code: str, msg: str) -> Response:
    # Legacy quirk: application errors are HTTP 200 with an error code in the body.
    return xml_response({"RC": code, "MSG": msg})
