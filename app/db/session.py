"""
Async SQLAlchemy engine + session factory.

Key points:
- AsyncEngine wraps asyncpg under the hood.
- AsyncSessionLocal is a factory; each request gets its own session.
- expire_on_commit=False keeps loaded objects readable after commit
  without issuing an extra SELECT — important in async code where
  implicit I/O would fail.
"""

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,       # set True to log every SQL statement (useful while learning)
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,  # reconnect if the connection went stale
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)
