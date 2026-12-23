"""Mandate agent API entry point."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from mandate_common.settings import get_settings
from mandate_common.telemetry import setup_telemetry
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from agent_api.agent.service import AgentService
from agent_api.db import get_engine
from agent_api.llm import make_llm
from agent_api.llm.base import LLM
from agent_api.rag.embed import get_embedder
from agent_api.routers_agent import router as agent_router
from agent_api.routers_audit import router as audit_router
from agent_api.routers_auth import admin_router
from agent_api.routers_auth import router as auth_router

CHECKPOINT_SCHEMA = "lg_checkpoints"


def create_app(llm: LLM | None = None) -> FastAPI:
    s = get_settings()
    setup_telemetry("agent-api", s)
    if not HTTPXClientInstrumentor().is_instrumented_by_opentelemetry:
        HTTPXClientInstrumentor().instrument()  # outgoing MCP calls carry traceparent

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = AsyncConnectionPool(
            conninfo=s.app_db_dsn,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
                "options": f"-c search_path={CHECKPOINT_SCHEMA}",
            },
            min_size=1,
            max_size=10,
            open=False,
        )
        await pool.open()
        checkpointer = AsyncPostgresSaver(pool)  # tables are created by migration 0005, not at runtime
        app.state.agent = AgentService(llm or make_llm(s.llm_provider, s.llm_model), get_engine(), checkpointer, s)
        # Load the embedding model before serving so the first user query does not pay the cold start.
        await asyncio.to_thread(lambda: get_embedder().embed_query("warmup"))
        try:
            yield
        finally:
            await pool.close()

    app = FastAPI(title="Mandate Agent API", version="0.1.0", lifespan=lifespan)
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

    @app.get("/meta", tags=["ops"])
    async def meta() -> dict[str, object]:
        agent: AgentService = app.state.agent
        fake = agent.llm.provider.startswith("fake")
        return {
            "llm_provider": agent.llm.provider,
            "llm_model": agent.llm.model,
            "fake_llm": fake,
            "notice": "Running with the deterministic fake LLM (no API key configured)." if fake else None,
        }

    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(agent_router)
    app.include_router(audit_router)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz")
    return app


app = create_app()
