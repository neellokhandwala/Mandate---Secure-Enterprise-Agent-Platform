"""Run the MCP server over streamable HTTP: python -m mcp_server"""

from __future__ import annotations

import logging

import uvicorn
from mandate_common.runtime import configure_logging, enforce_settings
from mandate_common.settings import get_settings
from mandate_common.telemetry import setup_telemetry
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

from mcp_server.server import build_server


def main() -> None:
    s = get_settings()
    configure_logging(s, logging.INFO)
    # The MCP server only verifies tokens; it must never hold the signing key.
    enforce_settings(s, "mcp-server", {"verify_key", "mcp_db", "legacy_client"})
    setup_telemetry("mcp-server", s)
    HTTPXClientInstrumentor().instrument()  # legacy-system calls become child spans
    app = build_server(s).streamable_http_app()
    # Selector loop: psycopg async does not support the Windows Proactor loop.
    uvicorn.run(
        app,
        host=s.mcp_host,
        port=s.mcp_port,
        loop="asyncio:SelectorEventLoop",
        log_level="info",
        proxy_headers=True,
        server_header=False,
    )


if __name__ == "__main__":
    main()
