"""Environment for evaluation runs: dedicated database, fresh seed, legacy + MCP subprocesses."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL_PORTS = {"legacy": 19001, "mcp": 19002}


def configure_env(db_name: str = "mandate_eval") -> None:
    """Must run before anything calls get_settings()."""
    os.environ.setdefault("POSTGRES_DB", db_name)
    os.environ.setdefault("MCP_URL", f"http://127.0.0.1:{EVAL_PORTS['mcp']}/mcp")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("OTEL_CONSOLE", "false")
    sys.path.insert(0, str(ROOT / "scripts"))


class Service:
    def __init__(self, name: str, args: list[str], env: dict[str, str], port: int) -> None:
        log_dir = ROOT / ".run" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log = open(log_dir / f"eval-{name}.log", "wb")
        self.proc = subprocess.Popen(
            [sys.executable, *args], cwd=ROOT, env={**os.environ, **env}, stdout=self._log, stderr=subprocess.STDOUT
        )
        self._wait(f"http://127.0.0.1:{port}/healthz", name)

    def _wait(self, url: str, name: str) -> None:
        import httpx

        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                if httpx.get(url, timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if self.proc.poll() is not None:
                break
            time.sleep(0.3)
        self.stop()
        raise RuntimeError(f"{name} did not start; see .run/logs/eval-{name}.log")

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self._log.close()


def prepare_database() -> None:
    """Create the eval database if needed, migrate it and load a fresh deterministic seed (with embeddings)."""
    from mandate_common.settings import get_settings

    s = get_settings()
    if os.environ.get("MANDATE_EXTERNAL_DB") != "1":
        import devdb

        devdb.start()
    else:
        import psycopg

        admin = s.admin_db_url.replace("postgresql+psycopg", "postgresql").rsplit("/", 1)[0] + "/postgres"
        with psycopg.connect(admin, autocommit=True) as conn:
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (s.postgres_db,)).fetchone():
                conn.execute(f'CREATE DATABASE "{s.postgres_db}"')
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    import seed_data
    from agent_api.rag.ingest import RAG_TABLES, ingest_all
    from mandate_common.synthetic import generate

    seed_data.write(generate(42), RAG_TABLES)
    ingest_all()


def start_services() -> list[Service]:
    from mandate_common.runtime import scoped_env

    legacy = Service(
        "legacy",
        ["-m", "uvicorn", "legacy_system.app:app", "--port", str(EVAL_PORTS["legacy"])],
        {**scoped_env("legacy-system"), "CHAOS_MODE": "false"},
        EVAL_PORTS["legacy"],
    )
    try:
        mcp = Service(
            "mcp",
            ["-m", "mcp_server"],
            {
                **scoped_env("mcp-server"),
                "LEGACY_URL": f"http://127.0.0.1:{EVAL_PORTS['legacy']}",
                "MCP_PORT": str(EVAL_PORTS["mcp"]),
                "MCP_URL": os.environ["MCP_URL"],
            },
            EVAL_PORTS["mcp"],
        )
    except Exception:
        legacy.stop()
        raise
    return [legacy, mcp]
