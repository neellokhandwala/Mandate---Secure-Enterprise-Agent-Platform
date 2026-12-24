"""Process-level runtime setup: configuration checks and logging."""

from __future__ import annotations

import json
import logging
import sys
from typing import Literal

from mandate_common.settings import Settings
from mandate_common.tracing import current_trace_id

Need = Literal["signing_key", "verify_key", "app_db", "mcp_db", "legacy_db", "legacy_client", "demo"]

_PLACEHOLDER_PREFIXES = ("change-me", "changeme")


# Secrets each service must NOT receive (least privilege). Values are blanked in the service's environment,
# which takes precedence over .env. Used by scripts/tasks.py, the test/eval harnesses; mirrored in docker-compose.yml.
_ALL_SECRETS = (
    "POSTGRES_PASSWORD",
    "APP_DB_PASSWORD",
    "MCP_DB_PASSWORD",
    "LEGACY_DB_PASSWORD",
    "JWT_PRIVATE_KEY",
    "LEGACY_CLIENT_SECRET",
    "DEMO_PASSWORD",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "LANGFUSE_SECRET_KEY",
)
SERVICE_SECRETS: dict[str, frozenset[str]] = {
    "legacy-system": frozenset({"LEGACY_DB_PASSWORD", "LEGACY_CLIENT_SECRET"}),
    "mcp-server": frozenset({"MCP_DB_PASSWORD", "LEGACY_CLIENT_SECRET", "LANGFUSE_SECRET_KEY"}),
    "agent-api": frozenset(
        {"APP_DB_PASSWORD", "JWT_PRIVATE_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "LANGFUSE_SECRET_KEY"}
    ),
}


def scoped_env(service: str) -> dict[str, str]:
    """Environment overrides that blank every secret the service does not need."""
    keep = SERVICE_SECRETS[service]
    return {name: "" for name in _ALL_SECRETS if name not in keep}


class ConfigError(RuntimeError):
    pass


def _placeholder(value: str) -> bool:
    return not value or value.lower().startswith(_PLACEHOLDER_PREFIXES)


def check_settings(s: Settings, service: str, needs: set[Need]) -> list[str]:
    """Return configuration problems. In production any problem is fatal; in development they are warnings."""
    problems: list[str] = []
    secret_fields = {
        "signing_key": ("JWT_PRIVATE_KEY", s.jwt_private_key.get_secret_value()),
        "verify_key": ("JWT_PUBLIC_KEY", s.jwt_public_key),
        "app_db": ("APP_DB_PASSWORD", s.app_db_password.get_secret_value()),
        "mcp_db": ("MCP_DB_PASSWORD", s.mcp_db_password.get_secret_value()),
        "legacy_db": ("LEGACY_DB_PASSWORD", s.legacy_db_password.get_secret_value()),
        "legacy_client": ("LEGACY_CLIENT_SECRET", s.legacy_client_secret.get_secret_value()),
    }
    for need in needs:
        if need in secret_fields:
            name, value = secret_fields[need]
            if _placeholder(value):
                problems.append(f"{name} is missing or a placeholder (run scripts/gen_secrets.py)")
    if s.is_production:
        if "verify_key" in needs and not s.session_cookie_secure and service == "agent-api":
            problems.append("SESSION_COOKIE_SECURE must be true in production (serve over HTTPS)")
        if s.chaos_mode:
            problems.append("CHAOS_MODE must be false in production")
        if s.llm_provider.startswith("fake"):
            problems.append("LLM_PROVIDER is a fake model; configure a real model for production")
        if "demo" in needs and s.demo_password.get_secret_value():
            problems.append("DEMO_PASSWORD must be empty in production (it is only for seeding demo users)")
    return problems


def enforce_settings(s: Settings, service: str, needs: set[Need]) -> None:
    problems = check_settings(s, service, needs)
    log = logging.getLogger(service)
    if problems and s.is_production:
        raise ConfigError(f"{service}: refusing to start in production: " + "; ".join(problems))
    for p in problems:
        log.warning("configuration: %s", p)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        trace_id = current_trace_id()
        if trace_id:
            payload["trace_id"] = trace_id
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(s: Settings, level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stdout)
    if s.log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
