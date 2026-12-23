"""Document chunks with pgvector embeddings, full-text search and ACL columns.

Revision ID: 0004
Revises: 0003
"""

from alembic import op
from mandate_common.settings import get_settings

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    app_user = get_settings().app_db_user
    op.execute(
        """
        CREATE TABLE app.doc_chunks (
            chunk_id       varchar(24) PRIMARY KEY,
            doc_id         varchar(16) NOT NULL REFERENCES app.documents(doc_id) ON DELETE CASCADE,
            chunk_idx      integer NOT NULL,
            doc_type       varchar(32) NOT NULL,
            title          varchar(300) NOT NULL,
            text           text NOT NULL,
            embedding      vector(384) NOT NULL,
            tsv            tsvector GENERATED ALWAYS AS (to_tsvector('english', title || ' ' || text)) STORED,
            -- ACL columns copied from the parent document so filtering happens inside the vector query
            tenant_id      varchar(40) NOT NULL,
            region         varchar(8)  NOT NULL,
            min_role       varchar(32) NOT NULL,
            min_role_rank  smallint    NOT NULL,
            sensitivity    varchar(16) NOT NULL,
            owner_id       varchar(40),
            quote_id       varchar(16),
            content_hash   char(64) NOT NULL
        );
        CREATE INDEX doc_chunks_tsv_idx ON app.doc_chunks USING gin (tsv);
        CREATE INDEX doc_chunks_acl_idx ON app.doc_chunks (tenant_id, region, owner_id);
        CREATE INDEX doc_chunks_quote_idx ON app.doc_chunks (quote_id);

        -- Re-seeding must not re-embed unchanged text.
        CREATE TABLE app.embedding_cache (
            content_hash  char(64) NOT NULL,
            model         varchar(80) NOT NULL,
            embedding     vector(384) NOT NULL,
            PRIMARY KEY (content_hash, model)
        );
        """
    )
    op.execute(f'GRANT SELECT ON app.doc_chunks TO "{app_user}"')


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.doc_chunks, app.embedding_cache")
