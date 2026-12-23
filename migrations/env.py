from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from mandate_common.settings import get_settings
from sqlalchemy import create_engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def run_migrations_online() -> None:
    url = config.attributes.get("url") or get_settings().admin_db_url
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, version_table_schema="public")
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run_migrations_online()
