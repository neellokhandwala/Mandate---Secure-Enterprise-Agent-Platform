from __future__ import annotations

import json

import pytest
from mandate_common.audit import GENESIS_HASH, compute_row_hash
from mandate_common.auth import generate_keypair
from mandate_common.runtime import ConfigError, check_settings, enforce_settings, scoped_env
from mandate_common.settings import Settings

PRIV, PUB = generate_keypair()


def _settings(**kw) -> Settings:
    base = {
        "jwt_private_key": PRIV,
        "jwt_public_key": PUB,
        "app_db_password": "x" * 20,
        "mcp_db_password": "y" * 20,
        "legacy_client_secret": "z" * 20,
        "legacy_db_password": "w" * 20,
        "llm_provider": "openai",
        "demo_password": "",
        "session_cookie_secure": True,
    }
    return Settings(_env_file=None, **{**base, **kw})


def test_production_refuses_placeholders_and_insecure_settings():
    bad = _settings(
        app_env="production",
        app_db_password="change-me-app",
        session_cookie_secure=False,
        llm_provider="fake",
        chaos_mode=True,
    )
    problems = check_settings(bad, "agent-api", {"signing_key", "verify_key", "app_db"})
    joined = " | ".join(problems)
    for needle in ("APP_DB_PASSWORD", "SESSION_COOKIE_SECURE", "LLM_PROVIDER", "CHAOS_MODE"):
        assert needle in joined
    with pytest.raises(ConfigError):
        enforce_settings(bad, "agent-api", {"signing_key", "verify_key", "app_db"})


def test_production_accepts_complete_configuration_and_development_only_warns():
    enforce_settings(_settings(app_env="production"), "agent-api", {"signing_key", "verify_key", "app_db"})
    enforce_settings(_settings(app_db_password="change-me"), "agent-api", {"app_db"})  # dev: warning only


def test_each_service_only_keeps_the_secrets_it_needs():
    mcp = scoped_env("mcp-server")
    assert mcp["JWT_PRIVATE_KEY"] == "" and mcp["APP_DB_PASSWORD"] == "" and mcp["POSTGRES_PASSWORD"] == ""
    assert "MCP_DB_PASSWORD" not in mcp and "LEGACY_CLIENT_SECRET" not in mcp
    api = scoped_env("agent-api")
    assert "JWT_PRIVATE_KEY" not in api and api["MCP_DB_PASSWORD"] == "" and api["LEGACY_CLIENT_SECRET"] == ""
    legacy = scoped_env("legacy-system")
    assert legacy["JWT_PRIVATE_KEY"] == "" and legacy["APP_DB_PASSWORD"] == ""


def _chain(n: int, actor: str = "u") -> list[dict]:
    rows, prev = [], GENESIS_HASH
    for i in range(n):
        r = {
            "id": i + 1,
            "ts": "2026-01-01T00:00:00+00:00",
            "tenant_id": "t",
            "source": "s",
            "event": "e",
            "actor_id": f"{actor}{i}",
            "actor_role": "r",
            "run_id": None,
            "trace_id": None,
            "tool": None,
            "args_json": "{}",
            "decision": "allowed",
            "result_status": "ok",
            "detail": None,
            "prev_hash": prev,
        }
        r["row_hash"] = compute_row_hash(prev, r)
        prev = r["row_hash"]
        rows.append(r)
    return rows


def test_anchor_detects_a_fully_recomputed_chain(tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
    from audit_anchor import check_anchor_rows

    original = _chain(5)
    (tmp_path / "anchor-000000000003.json").write_text(json.dumps({"id": 3, "row_hash": original[2]["row_hash"]}))
    assert check_anchor_rows(original, tmp_path) == []
    rewritten = _chain(5, actor="mallory")  # internally consistent, so the chain alone cannot tell
    problems = check_anchor_rows(rewritten, tmp_path)
    assert len(problems) == 1 and "rewritten" in problems[0]
    assert "missing" in check_anchor_rows(original[:2], tmp_path)[0]
