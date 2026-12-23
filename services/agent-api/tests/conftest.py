from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest


@pytest.fixture(scope="session")
async def api(database) -> AsyncIterator[httpx.AsyncClient]:
    from agent_api.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://agent-api", timeout=120) as client:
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
