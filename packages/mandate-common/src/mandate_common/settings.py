"""Central configuration loaded from environment variables (and .env for local development)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists() and (parent / "packages").is_dir():
            return parent
    return Path.cwd()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(repo_root() / ".env"), env_file_encoding="utf-8", extra="ignore")

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "mandate"
    postgres_superuser: str = "postgres"
    postgres_password: SecretStr = SecretStr("")
    app_db_user: str = "mandate_app"
    app_db_password: SecretStr = SecretStr("")
    legacy_db_user: str = "legacy_app"
    legacy_db_password: SecretStr = SecretStr("")

    jwt_secret: SecretStr = SecretStr("")
    jwt_ttl_minutes: int = 60
    jwt_issuer: str = "mandate-agent-api"
    jwt_audience: str = "mandate"
    tenant_id: str = "t_default"
    demo_password: SecretStr = SecretStr("")

    legacy_url: str = "http://localhost:8001"
    legacy_client_id: str = "mandate-mcp"
    legacy_client_secret: SecretStr = SecretStr("")
    legacy_session_ttl_seconds: int = 600
    chaos_mode: bool = False
    chaos_error_rate: float = 0.2
    chaos_max_delay_ms: int = 1500

    mcp_url: str = "http://localhost:8002/mcp"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8002
    # Host headers accepted by the MCP server (DNS-rebinding protection).
    mcp_allowed_hosts: str = "localhost:*,127.0.0.1:*,mcp-server:*"
    agent_api_url: str = "http://localhost:8000"
    legacy_timeout_seconds: float = 5.0
    legacy_max_attempts: int = 4

    llm_provider: str = "fake"
    llm_model: str = "fake-scripted"

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    hf_home: str = ".hf-cache"

    max_tool_calls_per_run: int = 40
    run_timeout_seconds: int = 120

    otel_console: bool = False
    otel_exporter_otlp_endpoint: str = ""
    langfuse_otlp_endpoint: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")

    cors_origins: str = "http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def _url(self, driver: str, user: str, password: SecretStr) -> str:
        pw = quote_plus(password.get_secret_value())
        return f"{driver}://{user}:{pw}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"

    @property
    def app_db_url(self) -> str:
        return self._url("postgresql+psycopg", self.app_db_user, self.app_db_password)

    @property
    def app_db_dsn(self) -> str:
        """Plain libpq DSN (used by the LangGraph Postgres checkpointer)."""
        return self._url("postgresql", self.app_db_user, self.app_db_password)

    @property
    def legacy_db_url(self) -> str:
        return self._url("postgresql+psycopg", self.legacy_db_user, self.legacy_db_password)

    @property
    def admin_db_url(self) -> str:
        return self._url("postgresql+psycopg", self.postgres_superuser, self.postgres_password)


@lru_cache
def get_settings() -> Settings:
    return Settings()
