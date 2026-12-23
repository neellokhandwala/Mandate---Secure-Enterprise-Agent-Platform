"""Admin user management needs column-level UPDATE on app.users.

Revision ID: 0002
Revises: 0001
"""

from alembic import op
from mandate_common.settings import get_settings

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    app_user = get_settings().app_db_user
    # Only role/region/active may change; ids, emails and password hashes are immutable for the app role.
    op.execute(f'GRANT UPDATE (role, region, active) ON app.users TO "{app_user}"')


def downgrade() -> None:
    app_user = get_settings().app_db_user
    op.execute(f'REVOKE UPDATE (role, region, active) ON app.users FROM "{app_user}"')
