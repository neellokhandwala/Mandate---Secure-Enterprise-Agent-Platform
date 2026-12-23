"""Export the agent-api OpenAPI schema and the MCP tool catalogue to docs/ (no running services needed)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


async def mcp_tools() -> list[dict]:
    from mcp_server.server import build_server

    tools = await build_server().list_tools()
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.inputSchema,
            "annotations": t.annotations.model_dump(exclude_none=True) if t.annotations else {},
        }
        for t in tools
    ]


def main() -> None:
    from agent_api.main import create_app

    docs = ROOT / "docs"
    (docs / "openapi.json").write_text(json.dumps(create_app().openapi(), indent=2) + "\n", encoding="utf-8")
    loop = asyncio.SelectorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    tools = loop.run_until_complete(mcp_tools())
    (docs / "mcp-tools.json").write_text(json.dumps(tools, indent=2) + "\n", encoding="utf-8")
    print(f"wrote docs/openapi.json and docs/mcp-tools.json ({len(tools)} tools)")


if __name__ == "__main__":
    main()
