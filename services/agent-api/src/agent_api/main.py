"""Mandate agent API entry point."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from mandate_common.settings import get_settings

from agent_api.routers_auth import admin_router
from agent_api.routers_auth import router as auth_router


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="Mandate Agent API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_router)
    app.include_router(admin_router)
    return app


app = create_app()
