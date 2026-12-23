from __future__ import annotations

from functools import lru_cache

from mandate_common.settings import get_settings
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(get_settings().app_db_url, pool_pre_ping=True, pool_size=10, max_overflow=10)
