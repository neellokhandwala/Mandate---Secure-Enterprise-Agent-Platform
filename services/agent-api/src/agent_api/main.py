"""Mandate agent API entry point."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from mandate_common.runtime import configure_logging, enforce_settings
from mandate_common.settings import get_settings
from mandate_common.telemetry import setup_telemetry
from mandate_common.tracing import current_trace_id
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text

from agent_api.agent.service import AgentService
from agent_api.db import get_engine
from agent_api.deps import CSRF_HEADER
from agent_api.llm import make_llm
from agent_api.llm.base import LLM
from agent_api.rag.embed import get_embedder
from agent_api.routers_agent import router as agent_router
from agent_api.routers_audit import router as audit_router
from agent_api.routers_auth import admin_router
from agent_api.routers_auth import router as auth_router

CHECKPOINT_SCHEMA = "lg_checkpoints"
log = logging.getLogger("agent_api")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
# The API only serves JSON and server-sent events; Swagger UI (/docs) needs its CDN assets.
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


def create_app(llm: LLM | None = None) -> FastAPI:
    s = get_settings()
    if s.log_format == "json":
        configure_logging(s)
    enforce_settings(s, "agent-api", {"signing_key", "verify_key", "app_db"})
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

    docs = s.api_docs_enabled
    app = FastAPI(
        title="Mandate Agent API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    if s.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=s.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH"],
            allow_headers=["Authorization", "Content-Type", CSRF_HEADER],
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if not request.url.path.startswith(DOCS_PATHS):
            response.headers.setdefault("Content-Security-Policy", API_CSP)
        response.headers.setdefault("Cache-Control", "no-store")
        if s.session_cookie_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        trace_id = current_trace_id()
        log.exception("unhandled error on %s %s (trace %s)", request.method, request.url.path, trace_id)
        return JSONResponse({"detail": "internal error", "trace_id": trace_id}, status_code=500)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        """Liveness: the process is up."""
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"])
    async def readyz() -> JSONResponse:
        """Readiness: the database is reachable and the agent is initialised."""
        try:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
            ready = hasattr(app.state, "agent")
        except Exception:
            log.exception("readiness check failed")
            ready = False
        return JSONResponse({"status": "ready" if ready else "unavailable"}, status_code=200 if ready else 503)

    @app.get("/meta", tags=["ops"])
    async def meta() -> dict[str, object]:
        agent: AgentService = app.state.agent
        fake = agent.llm.provider.startswith("fake")
        return {
            "llm_provider": agent.llm.provider,
            "llm_model": agent.llm.model,
            "fake_llm": fake,
            "environment": "production" if s.is_production else "development",
            "demo_mode": not s.is_production,
        }

    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(agent_router)
    app.include_router(audit_router)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz")
    return app


app = create_app()
