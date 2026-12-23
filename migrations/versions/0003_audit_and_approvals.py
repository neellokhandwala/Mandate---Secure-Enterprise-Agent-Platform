"""Hash-chained audit log and approval tables.

Revision ID: 0003
Revises: 0002
"""

from alembic import op
from mandate_common.settings import get_settings

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    app_user = get_settings().app_db_user
    op.execute(
        """
        CREATE TABLE app.audit_log (
            id            bigserial PRIMARY KEY,
            ts            timestamptz NOT NULL,
            tenant_id     varchar(40) NOT NULL,
            source        varchar(20) NOT NULL,
            event         varchar(40) NOT NULL,
            actor_id      varchar(40) NOT NULL,
            actor_role    varchar(32) NOT NULL,
            run_id        varchar(40),
            trace_id      varchar(32),
            tool          varchar(40),
            args_json     text NOT NULL,
            decision      varchar(16) NOT NULL,
            result_status varchar(16) NOT NULL,
            detail        text,
            prev_hash     char(64) NOT NULL,
            row_hash      char(64) NOT NULL UNIQUE
        );
        CREATE INDEX audit_log_run_idx ON app.audit_log (run_id);

        -- Append-only: block UPDATE/DELETE/TRUNCATE for everyone (defense in depth on top of grants).
        CREATE FUNCTION app.audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'app.audit_log is append-only';
        END $$;
        CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON app.audit_log
          FOR EACH ROW EXECUTE FUNCTION app.audit_log_immutable();
        CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON app.audit_log
          FOR EACH STATEMENT EXECUTE FUNCTION app.audit_log_immutable();

        CREATE TABLE app.approval_requests (
            approval_id       varchar(40) PRIMARY KEY,
            run_id            varchar(40) NOT NULL UNIQUE,
            tenant_id         varchar(40) NOT NULL,
            requester_id      varchar(40) NOT NULL,
            requester_role    varchar(32) NOT NULL,
            requester_region  varchar(8)  NOT NULL,
            status            varchar(16) NOT NULL DEFAULT 'pending',
            actions           jsonb NOT NULL,
            summary           text,
            created_at        timestamptz NOT NULL DEFAULT now(),
            decided_at        timestamptz,
            decided_by        varchar(40),
            decided_by_role   varchar(32),
            decision_comment  text,
            CONSTRAINT approval_status_chk CHECK (status IN ('pending','approved','rejected'))
        );
        CREATE TABLE app.approved_actions (
            action_id        varchar(40) PRIMARY KEY,
            approval_id      varchar(40) NOT NULL REFERENCES app.approval_requests(approval_id),
            tenant_id        varchar(40) NOT NULL,
            tool             varchar(40) NOT NULL,
            args             jsonb NOT NULL,
            args_hash        char(64) NOT NULL,
            quote_id         varchar(16) NOT NULL,
            requester_id     varchar(40) NOT NULL,
            approver_id      varchar(40) NOT NULL,
            approved_at      timestamptz NOT NULL DEFAULT now(),
            idempotency_key  varchar(128) NOT NULL UNIQUE,
            executed_at      timestamptz,
            result_status    varchar(16),
            result           jsonb,
            CONSTRAINT approved_actions_sod_chk CHECK (approver_id <> requester_id)
        );
        """
    )
    op.execute(
        f"""
        GRANT SELECT, INSERT ON app.audit_log TO "{app_user}";
        REVOKE UPDATE, DELETE, TRUNCATE ON app.audit_log FROM "{app_user}";
        GRANT USAGE ON SEQUENCE app.audit_log_id_seq TO "{app_user}";
        GRANT SELECT, INSERT ON app.approval_requests, app.approved_actions TO "{app_user}";
        GRANT UPDATE (status, decided_at, decided_by, decided_by_role, decision_comment, actions)
            ON app.approval_requests TO "{app_user}";
        GRANT UPDATE (executed_at, result_status, result) ON app.approved_actions TO "{app_user}";
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.approved_actions, app.approval_requests")
    op.execute("DROP TABLE IF EXISTS app.audit_log")
    op.execute("DROP FUNCTION IF EXISTS app.audit_log_immutable()")
