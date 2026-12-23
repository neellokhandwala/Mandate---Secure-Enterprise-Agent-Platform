"""Runs, run events and the LangGraph checkpoint schema.

Revision ID: 0005
Revises: 0004
"""

import psycopg
from alembic import op
from mandate_common.settings import get_settings

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

CHECKPOINT_SCHEMA = "lg_checkpoints"


def upgrade() -> None:
    s = get_settings()
    app_user = s.app_db_user
    op.execute(
        """
        CREATE TABLE app.runs (
            run_id         varchar(40) PRIMARY KEY,
            tenant_id      varchar(40) NOT NULL,
            user_id        varchar(40) NOT NULL,
            user_role      varchar(32) NOT NULL,
            user_region    varchar(8)  NOT NULL,
            request        text NOT NULL,
            intent         varchar(40),
            status         varchar(24) NOT NULL,
            answer         text,
            approval_id    varchar(40),
            llm_provider   varchar(40) NOT NULL,
            llm_model      varchar(80) NOT NULL,
            prompt_version varchar(16) NOT NULL,
            tool_calls     integer NOT NULL DEFAULT 0,
            input_tokens   integer NOT NULL DEFAULT 0,
            output_tokens  integer NOT NULL DEFAULT 0,
            est_cost_usd   numeric(12, 6) NOT NULL DEFAULT 0,
            latency_ms     integer,
            trace_id       varchar(32),
            error          text,
            created_at     timestamptz NOT NULL DEFAULT now(),
            updated_at     timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX runs_user_idx ON app.runs (tenant_id, user_id, created_at DESC);
        CREATE TABLE app.run_events (
            id          bigserial PRIMARY KEY,
            run_id      varchar(40) NOT NULL REFERENCES app.runs(run_id),
            ts          timestamptz NOT NULL DEFAULT now(),
            kind        varchar(24) NOT NULL,
            name        varchar(80) NOT NULL,
            latency_ms  integer,
            data        jsonb NOT NULL DEFAULT '{}'::jsonb
        );
        CREATE INDEX run_events_run_idx ON app.run_events (run_id, id);
        """
    )
    op.execute(
        f"""
        GRANT SELECT, INSERT, UPDATE ON app.runs TO "{app_user}";
        GRANT SELECT, INSERT ON app.run_events TO "{app_user}";
        GRANT USAGE ON SEQUENCE app.run_events_id_seq TO "{app_user}";
        """
    )
    # LangGraph creates its own tables; run its setup as the migration role (on its own autocommit
    # connection, so the schema must be created there too), then grant DML to the app role.
    from langgraph.checkpoint.postgres import PostgresSaver

    dsn = s.admin_db_url.replace("postgresql+psycopg", "postgresql")
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {CHECKPOINT_SCHEMA}")
        conn.execute(f"REVOKE ALL ON SCHEMA {CHECKPOINT_SCHEMA} FROM PUBLIC")
        conn.execute(f'GRANT USAGE ON SCHEMA {CHECKPOINT_SCHEMA} TO "{app_user}"')
    with psycopg.connect(dsn, autocommit=True, options=f"-c search_path={CHECKPOINT_SCHEMA}") as conn:
        PostgresSaver(conn).setup()  # type: ignore[arg-type]
    op.execute(
        f"""
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {CHECKPOINT_SCHEMA} TO "{app_user}";
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {CHECKPOINT_SCHEMA} TO "{app_user}";
        """
    )


def downgrade() -> None:
    op.execute(f"DROP SCHEMA IF EXISTS {CHECKPOINT_SCHEMA} CASCADE")
    op.execute("DROP TABLE IF EXISTS app.run_events, app.runs")
