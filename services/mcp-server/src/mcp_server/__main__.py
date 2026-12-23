"""Run the MCP server over streamable HTTP: python -m mcp_server"""

from __future__ import annotations

import logging

import uvicorn
from mandate_common.settings import get_settings
from mandate_common.telemetry import setup_telemetry
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

from mcp_server.server import build_server


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    s = get_settings()
    setup_telemetry("mcp-server", s)
    HTTPXClientInstrumentor().instrument()  # legacy-system calls become child spans
    app = build_server(s).streamable_http_app()
    # Selector loop: psycopg async does not support the Windows Proactor loop.
    uvicorn.run(app, host=s.mcp_host, port=s.mcp_port, loop="asyncio:SelectorEventLoop", log_level="info")


if __name__ == "__main__":
    main()
