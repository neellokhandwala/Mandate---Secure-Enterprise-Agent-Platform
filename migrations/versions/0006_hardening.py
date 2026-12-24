"""Hardening: separate MCP DB role, login throttling table, admin user creation/password reset grants.

Revision ID: 0006
Revises: 0005
"""

from alembic import op
from mandate_common.settings import get_settings

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

USER_COLUMNS_NO_HASH = "user_id, email, display_name, role, region, active, tenant_id"


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    s = get_settings()
    app_user, mcp_user = s.app_db_user, s.mcp_db_user
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {_lit(mcp_user)}) THEN
            CREATE ROLE "{mcp_user}" LOGIN;
          END IF;
        END $$;
        """
    )
    op.execute(f'ALTER ROLE "{mcp_user}" WITH LOGIN PASSWORD {_lit(s.mcp_db_password.get_secret_value())}')

    # MCP server: read users without password hashes, read approvals, mark approved actions executed,
    # append to the audit log. It cannot create or change approvals.
    op.execute(
        f"""
        GRANT USAGE ON SCHEMA app TO "{mcp_user}";
        GRANT SELECT ({USER_COLUMNS_NO_HASH}) ON app.users TO "{mcp_user}";
        GRANT SELECT ON app.approval_requests, app.approved_actions TO "{mcp_user}";
        GRANT UPDATE (executed_at, result_status, result) ON app.approved_actions TO "{mcp_user}";
        GRANT SELECT, INSERT ON app.audit_log TO "{mcp_user}";
        GRANT USAGE ON SEQUENCE app.audit_log_id_seq TO "{mcp_user}";
        """
    )
    # agent-api no longer needs to mark actions executed (only the MCP server does).
    op.execute(f'REVOKE UPDATE (executed_at, result_status, result) ON app.approved_actions FROM "{app_user}"')

    op.execute(
        """
        CREATE TABLE app.login_attempts (
            id        bigserial PRIMARY KEY,
            ts        timestamptz NOT NULL DEFAULT now(),
            username  varchar(200) NOT NULL,
            ip        varchar(64) NOT NULL,
            success   boolean NOT NULL
        );
        CREATE INDEX login_attempts_user_idx ON app.login_attempts (username, ts);
        CREATE INDEX login_attempts_ip_idx ON app.login_attempts (ip, ts);
        """
    )
    op.execute(
        f"""
        GRANT SELECT, INSERT, DELETE ON app.login_attempts TO "{app_user}";
        GRANT USAGE ON SEQUENCE app.login_attempts_id_seq TO "{app_user}";
        GRANT INSERT ON app.users TO "{app_user}";
        GRANT UPDATE (password_hash) ON app.users TO "{app_user}";
        """
    )


def downgrade() -> None:
    s = get_settings()
    app_user, mcp_user = s.app_db_user, s.mcp_db_user
    op.execute(f'REVOKE INSERT ON app.users FROM "{app_user}"')
    op.execute(f'REVOKE UPDATE (password_hash) ON app.users FROM "{app_user}"')
    op.execute("DROP TABLE IF EXISTS app.login_attempts")
    op.execute(f'GRANT UPDATE (executed_at, result_status, result) ON app.approved_actions TO "{app_user}"')
    op.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA app FROM "{mcp_user}"')
    op.execute(f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA app FROM "{mcp_user}"')
    op.execute(f'REVOKE USAGE ON SCHEMA app FROM "{mcp_user}"')
