"""Shared pytest fixtures.

Integration tests run against a dedicated `mandate_test` database (never the dev database). On machines
without Docker the embedded Postgres from scripts/devdb.py is started automatically. Services are started
as real subprocesses on test ports so tests exercise the same HTTP/MCP boundaries as production.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

if sys.platform == "win32":
    # psycopg async (and the LangGraph Postgres checkpointer) cannot run on the Proactor loop.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("POSTGRES_DB", "mandate_test")
os.environ.setdefault("OTEL_CONSOLE", "false")
os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "")
os.environ.setdefault("LLM_PROVIDER", "fake")
os.environ.setdefault("LLM_MODEL", "fake-scripted")
os.environ.setdefault("MCP_URL", "http://127.0.0.1:18002/mcp")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

sys.path.insert(0, str(ROOT / "scripts"))

TEST_PORTS = {"legacy": 18001, "legacy_chaos": 18011, "mcp": 18002, "mcp_chaos": 18012, "agent": 18000}


def _wait_http(url: str, timeout: float = 60.0) -> None:
    import httpx

    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2.0).status_code == 200:
                return
        except httpx.HTTPError as exc:
            last = exc
        time.sleep(0.3)
    raise RuntimeError(f"service at {url} did not become healthy: {last}")


class ServiceProcess:
    def __init__(self, name: str, args: list[str], env: dict[str, str], health_url: str) -> None:
        self.name = name
        self.log_path = ROOT / ".run" / "logs" / f"test-{name}.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "wb")
        self.proc = subprocess.Popen(
            args, cwd=ROOT, env={**os.environ, **env}, stdout=self._log, stderr=subprocess.STDOUT
        )
        try:
            _wait_http(health_url)
        except RuntimeError as exc:
            self.stop()
            raise RuntimeError(
                f"{name} failed to start; log:\n{self.log_path.read_text(errors='replace')[-3000:]}"
            ) from exc

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self._log.close()


@pytest.fixture(scope="session")
def settings():
    from mandate_common.settings import get_settings

    return get_settings()


@pytest.fixture(scope="session")
def database(settings) -> Iterator[None]:
    """Start (if needed) Postgres, create mandate_test, migrate and seed once per session."""
    if os.environ.get("MANDATE_EXTERNAL_DB") != "1":
        import devdb

        devdb.start()  # idempotent; creates POSTGRES_DB
    else:
        import psycopg

        admin = settings.admin_db_url.replace("postgresql+psycopg", "postgresql").rsplit("/", 1)[0] + "/postgres"
        with psycopg.connect(admin, autocommit=True) as conn:
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (settings.postgres_db,)).fetchone():
                conn.execute(f'CREATE DATABASE "{settings.postgres_db}"')
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    import seed_data
    from mandate_common.synthetic import generate

    ds = generate(42)
    extra: list[str] = []
    ingest = None
    try:
        from agent_api.rag.ingest import RAG_TABLES, ingest_all

        extra, ingest = RAG_TABLES, ingest_all
    except ImportError:
        pass
    seed_data.write(ds, extra)
    if ingest is not None:
        ingest()
    yield


@pytest.fixture(scope="session")
def dataset(database):
    """The exact synthetic dataset that was seeded (ground truth for assertions)."""
    from mandate_common.synthetic import generate

    return generate(42)


@pytest.fixture(scope="session")
def admin_engine(database, settings):
    from sqlalchemy import create_engine

    eng = create_engine(settings.admin_db_url)
    yield eng
    eng.dispose()


def start_service(
    name: str, module_args: list[str], port: int, env: dict[str, str] | None = None, service: str | None = None
) -> ServiceProcess:
    """Start a service subprocess. `service` applies production-style secret scoping (see mandate_common.runtime)."""
    from mandate_common.runtime import scoped_env

    scoped = scoped_env(service) if service else {}
    return ServiceProcess(
        name, [sys.executable, *module_args], {**scoped, **(env or {})}, f"http://127.0.0.1:{port}/healthz"
    )


@pytest.fixture(scope="session")
def legacy_service(database) -> Iterator[str]:
    port = TEST_PORTS["legacy"]
    svc = start_service(
        "legacy",
        ["-m", "uvicorn", "legacy_system.app:app", "--port", str(port)],
        port,
        {"CHAOS_MODE": "false"},
        service="legacy-system",
    )
    yield f"http://127.0.0.1:{port}"
    svc.stop()


@pytest.fixture(scope="session")
def legacy_chaos_service(database) -> Iterator[str]:
    port = TEST_PORTS["legacy_chaos"]
    svc = start_service(
        "legacy-chaos",
        ["-m", "uvicorn", "legacy_system.app:app", "--port", str(port)],
        port,
        {"CHAOS_MODE": "true", "CHAOS_ERROR_RATE": "0.3", "CHAOS_MAX_DELAY_MS": "300"},
        service="legacy-system",
    )
    yield f"http://127.0.0.1:{port}"
    svc.stop()


@pytest.fixture(scope="session")
def mcp_service(legacy_service) -> Iterator[str]:
    port = TEST_PORTS["mcp"]
    svc = start_service(
        "mcp",
        ["-m", "mcp_server"],
        port,
        {"LEGACY_URL": legacy_service, "MCP_PORT": str(port), "MCP_URL": f"http://127.0.0.1:{port}/mcp"},
        service="mcp-server",
    )
    yield f"http://127.0.0.1:{port}/mcp"
    svc.stop()


@pytest.fixture(scope="session")
def mcp_chaos_service(legacy_chaos_service) -> Iterator[str]:
    port = TEST_PORTS["mcp_chaos"]
    svc = start_service(
        "mcp-chaos",
        ["-m", "mcp_server"],
        port,
        {
            "LEGACY_URL": legacy_chaos_service,
            "MCP_PORT": str(port),
            "MCP_URL": f"http://127.0.0.1:{port}/mcp",
            "LEGACY_MAX_ATTEMPTS": "8",
            "LEGACY_TIMEOUT_SECONDS": "5",
        },
        service="mcp-server",
    )
    yield f"http://127.0.0.1:{port}/mcp"
    svc.stop()


@pytest.fixture(scope="session")
def token_for(dataset, settings):
    """Mint an access token for a seeded user (what agent-api would issue after login)."""
    from mandate_common.auth import Principal, issue_token
    from mandate_common.domain import Role

    def _tok(user_id: str, **extra) -> str:
        u = dataset.user(user_id)
        p = Principal(
            sub=u.user_id,
            role=Role(u.role),
            region=u.region,
            tenant_id=settings.tenant_id,
            name=u.display_name,
            **extra,
        )
        return issue_token(p)

    return _tok


@pytest.fixture(scope="session")
def service_factory():
    """Start arbitrary service subprocesses from tests (e.g. to kill and restart agent-api)."""
    return start_service
