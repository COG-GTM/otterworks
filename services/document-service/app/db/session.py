"""Database session management."""

from collections.abc import AsyncGenerator

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.db.base import Base

engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def _ensure_deleted_at_column(sync_conn) -> None:
    inspector = inspect(sync_conn)
    if "documents" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("documents")}
    if "deleted_at" not in cols:
        col_type = (
            "TIMESTAMP WITH TIME ZONE"
            if sync_conn.dialect.name == "postgresql"
            else "DATETIME"
        )
        sync_conn.execute(text(f"ALTER TABLE documents ADD COLUMN deleted_at {col_type}"))


async def init_db() -> None:
    """Create all tables and apply lightweight additive schema updates."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_deleted_at_column)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency injection for database sessions."""
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()
