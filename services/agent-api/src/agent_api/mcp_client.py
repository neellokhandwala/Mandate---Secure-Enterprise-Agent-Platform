"""MCP client used by agent-api. Forwards the end user's JWT (identity propagation), run id and trace context."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from opentelemetry import propagate


class MCPCaller:
    def __init__(self, session: ClientSession) -> None:
        self._session = session

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self._session.list_tools()
        return [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.inputSchema,
                "annotations": t.annotations.model_dump() if t.annotations else {},
            }
            for t in res.tools
        ]

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        res = await self._session.call_tool(tool, args)
        payload: Any = res.structuredContent
        if payload is None:
            text = "".join(getattr(c, "text", "") for c in res.content)
            try:
                payload = json.loads(text)
            except ValueError:
                payload = {"ok": False, "error": {"code": "tool_error", "message": text[:500]}}
        if isinstance(payload, dict) and "result" in payload and "ok" not in payload:
            payload = payload["result"]
        if res.isError and isinstance(payload, dict) and payload.get("ok") is not False:
            payload = {"ok": False, "error": {"code": "tool_error", "message": str(payload)[:500]}}
        return payload


@asynccontextmanager
async def mcp_session(
    url: str, token: str, run_id: str | None = None, http_timeout: float = 60.0
) -> AsyncIterator[MCPCaller]:
    headers = {"Authorization": f"Bearer {token}"}
    if run_id:
        headers["X-Run-Id"] = run_id
    propagate.inject(headers)  # W3C traceparent for a shared trace across services
    async with (
        httpx.AsyncClient(headers=headers, timeout=http_timeout) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield MCPCaller(session)
