"""Roles, legacy schema, app users and documents.

Revision ID: 0001
Revises:
"""

from alembic import op
from mandate_common.settings import get_settings

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _ensure_role(name: str, password: str) -> None:
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {_lit(name)}) THEN
            CREATE ROLE "{name}" LOGIN;
          END IF;
        END $$;
        """
    )
    op.execute(f'ALTER ROLE "{name}" WITH LOGIN PASSWORD {_lit(password)}')


def upgrade() -> None:
    s = get_settings()
    app_user, legacy_user = s.app_db_user, s.legacy_db_user
    _ensure_role(app_user, s.app_db_password.get_secret_value())
    _ensure_role(legacy_user, s.legacy_db_password.get_secret_value())

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE SCHEMA IF NOT EXISTS legacy")
    op.execute("CREATE SCHEMA IF NOT EXISTS app")
    op.execute(f'REVOKE ALL ON SCHEMA legacy FROM PUBLIC; GRANT USAGE ON SCHEMA legacy TO "{legacy_user}"')
    op.execute(f'REVOKE ALL ON SCHEMA app FROM PUBLIC; GRANT USAGE ON SCHEMA app TO "{app_user}"')

    # ---- legacy system: cryptic names, cents, numeric status codes ----
    op.execute(
        """
        CREATE TABLE legacy.cust_mst (
            cust_ref     varchar(12) PRIMARY KEY,
            cust_nm      varchar(120) NOT NULL,
            rgn_cd       varchar(8)  NOT NULL,
            cntct_nm     varchar(120) NOT NULL,
            cntct_email  varchar(200) NOT NULL,
            tenant_id    varchar(40) NOT NULL
        );
        CREATE TABLE legacy.qt_hdr (
            qt_id        varchar(16) PRIMARY KEY,
            cust_ref     varchar(12) NOT NULL REFERENCES legacy.cust_mst(cust_ref),
            ownr_id      varchar(40) NOT NULL,
            rgn_cd       varchar(8)  NOT NULL,
            amt_cents    bigint      NOT NULL,
            ccy_cd       varchar(3)  NOT NULL DEFAULT 'USD',
            qt_stat      smallint    NOT NULL,
            crt_dt       timestamptz NOT NULL,
            pnd_since_dt timestamptz,
            disc_pct_bp  integer     NOT NULL,
            mrgn_pct_bp  integer     NOT NULL,
            appr_id      varchar(40),
            lst_upd_dt   timestamptz NOT NULL,
            lst_upd_by   varchar(40) NOT NULL,
            tenant_id    varchar(40) NOT NULL
        );
        CREATE INDEX qt_hdr_stat_idx ON legacy.qt_hdr (qt_stat);
        CREATE TABLE legacy.qt_note (
            note_id   bigserial PRIMARY KEY,
            qt_id     varchar(16) NOT NULL REFERENCES legacy.qt_hdr(qt_id),
            note_txt  text NOT NULL,
            crt_by    varchar(40) NOT NULL,
            crt_dt    timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE legacy.mail_outbox (
            mail_id   bigserial PRIMARY KEY,
            qt_id     varchar(16) NOT NULL REFERENCES legacy.qt_hdr(qt_id),
            to_addr   varchar(200) NOT NULL,
            subj      varchar(300) NOT NULL,
            body      text NOT NULL,
            crt_by    varchar(40) NOT NULL,
            crt_dt    timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE legacy.appr_rule (
            rule_id          varchar(8) PRIMARY KEY,
            rule_desc        varchar(200) NOT NULL,
            max_amt_cents    bigint,
            max_disc_bp      integer,
            min_mrgn_bp      integer,
            appr_role_cd     varchar(40) NOT NULL
        );
        CREATE TABLE legacy.sess (
            sess_tok   varchar(64) PRIMARY KEY,
            client_id  varchar(60) NOT NULL,
            act_as     varchar(40) NOT NULL,
            exp_dt     timestamptz NOT NULL
        );
        CREATE TABLE legacy.idem (
            idem_key   varchar(128) PRIMARY KEY,
            op_cd      varchar(40) NOT NULL,
            resp_xml   text NOT NULL,
            crt_dt     timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        f"""
        GRANT SELECT ON ALL TABLES IN SCHEMA legacy TO "{legacy_user}";
        GRANT INSERT ON legacy.qt_note, legacy.mail_outbox, legacy.sess, legacy.idem TO "{legacy_user}";
        GRANT UPDATE ON legacy.qt_hdr TO "{legacy_user}";
        GRANT DELETE ON legacy.sess TO "{legacy_user}";
        GRANT USAGE ON ALL SEQUENCES IN SCHEMA legacy TO "{legacy_user}";
        """
    )

    # ---- Mandate app schema ----
    op.execute(
        """
        CREATE TABLE app.users (
            user_id        varchar(40) PRIMARY KEY,
            email          varchar(200) NOT NULL UNIQUE,
            display_name   varchar(120) NOT NULL,
            role           varchar(32) NOT NULL,
            region         varchar(8)  NOT NULL,
            password_hash  text NOT NULL,
            tenant_id      varchar(40) NOT NULL,
            active         boolean NOT NULL DEFAULT true,
            CONSTRAINT users_role_chk CHECK (role IN
                ('sales_rep','regional_manager','finance_approver','auditor','admin'))
        );
        CREATE TABLE app.documents (
            doc_id       varchar(16) PRIMARY KEY,
            doc_type     varchar(32) NOT NULL,
            title        varchar(300) NOT NULL,
            body         text NOT NULL,
            region       varchar(8)  NOT NULL,
            min_role     varchar(32) NOT NULL,
            sensitivity  varchar(16) NOT NULL,
            owner_id     varchar(40),
            quote_id     varchar(16),
            tenant_id    varchar(40) NOT NULL,
            created_at   timestamptz NOT NULL,
            CONSTRAINT documents_sensitivity_chk CHECK (sensitivity IN ('public','internal','restricted'))
        );
        CREATE INDEX documents_quote_idx ON app.documents (quote_id);
        """
    )
    op.execute(
        f"""
        GRANT SELECT ON app.users, app.documents TO "{app_user}";
        """
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS app CASCADE")
    op.execute("DROP SCHEMA IF EXISTS legacy CASCADE")
