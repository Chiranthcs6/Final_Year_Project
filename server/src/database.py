"""Async database engine, session factory, and schema initialisation.

Uses SQLAlchemy 2.x async engine under SQLModel. All access is async (rules.md
§5: never block the event loop). SQLite parent directories are created on demand.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from loguru import logger
from sqlalchemy import Connection, inspect
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

# Side-effect import: registers all tables on SQLModel.metadata for init_db().
from . import models as _models  # noqa: F401
from .config import get_settings


def _ensure_sqlite_parent(database_url: str) -> None:
    """Create the parent directory for a file-backed SQLite database URL."""
    marker = ":///"
    if "sqlite" in database_url and marker in database_url:
        raw_path = database_url.split(marker, 1)[1]
        if raw_path and raw_path != ":memory:":
            Path(raw_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_engine() -> AsyncEngine:
    """Return the process-wide async engine (cached)."""
    settings = get_settings()
    _ensure_sqlite_parent(settings.database_url)
    return create_async_engine(settings.database_url, echo=settings.debug, future=True)


@lru_cache
def _get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), class_=AsyncSession, expire_on_commit=False)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async session with commit/rollback safety."""
    async with _get_sessionmaker()() as session:
        yield session


@asynccontextmanager
async def session_scope() -> AsyncGenerator[AsyncSession, None]:
    """Standalone session context (for startup seeding / scripts, outside a request)."""
    async with _get_sessionmaker()() as session:
        yield session


def _backfill_from_sql(sql_type: str) -> str | None:
    """SQL literal to backfill existing rows for a new NOT NULL column, keyed by
    the compiled column type string (robust to SQLModel AutoString/Enum wrappers)."""
    upper = sql_type.upper()
    if "BOOL" in upper:
        return "0"
    if "INT" in upper:
        return "0"
    if any(kind in upper for kind in ("FLOAT", "REAL", "NUMERIC", "DECIMAL", "DOUBLE")):
        return "0"
    if any(kind in upper for kind in ("CHAR", "TEXT", "CLOB", "STRING")):
        return "''"
    if any(kind in upper for kind in ("DATE", "TIME")):
        return "CURRENT_TIMESTAMP"
    return None


def _sync_reconcile(sync_conn: Connection) -> None:
    """Additively add any columns present in the models but missing from the DB.

    A lightweight, dev-friendly stand-in for full migrations: handles the common
    'a new column was added to a model' case on SQLite in-place, without dropping
    data. Non-additive changes still require recreating the DB or a real migration.
    """
    inspector = inspect(sync_conn)
    for table in SQLModel.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue
        existing = {col["name"] for col in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing:
                continue
            column_sql = column.type.compile(dialect=sync_conn.dialect)
            literal = _backfill_from_sql(column_sql)
            if literal is None and column.nullable is False:
                raise RuntimeError(
                    f"schema reconcile: cannot add NOT NULL column "
                    f"{table.name}.{column.name} ({column_sql}) without a backfill "
                    f"default — recreate the database or add a migration"
                )
            ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column_sql}'
            if literal is not None:
                ddl += f" DEFAULT {literal}"
            sync_conn.exec_driver_sql(ddl)
            logger.warning("Schema reconcile: added column {}.{}", table.name, column.name)


async def _reconcile_schema() -> None:
    """Add missing columns to existing SQLite tables (additive schema evolution)."""
    engine = get_engine()
    if engine.dialect.name != "sqlite":
        return  # non-SQLite backends should use Alembic migrations
    async with engine.begin() as conn:
        await conn.run_sync(_sync_reconcile)


async def init_db() -> None:
    """Create missing tables, then additively reconcile columns on existing ones."""
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    await _reconcile_schema()


async def dispose_engine() -> None:
    """Dispose the engine's connection pool (call on shutdown)."""
    await get_engine().dispose()
