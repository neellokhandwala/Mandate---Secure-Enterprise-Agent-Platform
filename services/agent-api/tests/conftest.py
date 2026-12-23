from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest


@asynccontextmanager
async def app_client(llm=None) -> AsyncIterator[httpx.AsyncClient]:
    from agent_api.main import create_app

    app = create_app(llm=llm)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://agent-api", timeout=300) as client:
            client.app = app  # type: ignore[attr-defined]
            yield client


@pytest.fixture(scope="session")
async def api(database, mcp_service) -> AsyncIterator[httpx.AsyncClient]:
    async with app_client() as client:
        yield client


@pytest.fixture(scope="session")
async def adversarial_api(database, mcp_service) -> AsyncIterator[httpx.AsyncClient]:
    from agent_api.llm.fake import AdversarialLLM

    async with app_client(AdversarialLLM()) as client:
        yield client


@pytest.fixture(scope="session")
def demo_password(settings) -> str:
    return settings.demo_password.get_secret_value()


@pytest.fixture(scope="session")
def login(api, demo_password):
    cache: dict[str, str] = {}

    async def _login(user_id: str) -> dict[str, str]:
        if user_id not in cache:
            r = await api.post("/auth/token", data={"username": user_id, "password": demo_password})
            assert r.status_code == 200, r.text
            cache[user_id] = r.json()["access_token"]
        return {"Authorization": f"Bearer {cache[user_id]}"}

    return _login


def parse_sse(body: str) -> list[dict]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            events.append({"event": lines["event"], "data": json.loads(lines.get("data", "null"))})
    return events


@pytest.fixture(scope="session")
def chat(login):
    async def _chat(client: httpx.AsyncClient, user_id: str, message: str) -> tuple[str, list[dict]]:
        r = await client.post("/chat", json={"message": message}, headers=await login(user_id))
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/event-stream")
        events = parse_sse(r.text)
        assert events[0]["event"] == "run"
        return events[0]["data"]["run_id"], events

    return _chat
