"""Async SQLAlchemy database engine, session management, and initialization."""

from collections.abc import AsyncGenerator
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from backend.app.config import Settings, get_settings


class Base(DeclarativeBase):
    """Declarative base for all SQLAlchemy ORM models."""


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_configured_url: str | None = None


def normalize_async_database_url(database_url: str) -> str:
    """Convert Render/Postgres URLs (postgres:// or postgresql://) to asyncpg driver URL."""
    if database_url.startswith("postgres://"):
        return "postgresql+asyncpg://" + database_url[len("postgres://") :]
    if database_url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + database_url[len("postgresql://") :]
    return database_url


def _ensure_sqlite_dir(database_url: str) -> None:
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)


def get_engine(settings: Settings | None = None) -> AsyncEngine:
    """Return or lazily initialize the async SQLAlchemy engine."""
    global _engine, _session_factory, _configured_url
    cfg = settings or get_settings()
    db_url = normalize_async_database_url(cfg.database_url)
    if _engine is None or _configured_url != db_url:
        _ensure_sqlite_dir(db_url)
        connect_args = {}
        if db_url.startswith("sqlite"):
            connect_args["check_same_thread"] = False
        _engine = create_async_engine(
            db_url,
            echo=False,
            future=True,
            connect_args=connect_args,
        )
        _session_factory = async_sessionmaker(
            _engine, class_=AsyncSession, expire_on_commit=False
        )
        _configured_url = db_url
    return _engine


def get_session_factory(settings: Settings | None = None) -> async_sessionmaker[AsyncSession]:
    """Return the async session factory."""
    get_engine(settings)
    assert _session_factory is not None
    return _session_factory


async def init_db(settings: Settings | None = None) -> None:
    """Create database tables if they do not exist."""
    engine = get_engine(settings)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def dispose_db() -> None:
    """Dispose the active engine (useful for shutdown and test isolation)."""
    global _engine, _session_factory, _configured_url
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _configured_url = None


async def check_db_health(settings: Settings | None = None) -> bool:
    """Verify database connectivity with a lightweight query."""
    try:
        engine = get_engine(settings)
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    factory = get_session_factory()
    async with factory() as session:
        yield session
