from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_guard_engine: AsyncEngine | None = None
_guard_session_factory: async_sessionmaker[AsyncSession] | None = None
# Questions of agents share the process with the events of payments, but never a connection.
GUARD_CONNECTIONS = 4


def _database_url() -> str:
    database_url = get_settings().database_url
    if database_url is None or not database_url.get_secret_value():
        raise RuntimeError("Database URL is not configured")
    return database_url.get_secret_value()


def get_database_engine() -> AsyncEngine:
    global _engine

    if _engine is None:
        _engine = create_async_engine(_database_url(), pool_pre_ping=True)

    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory

    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_database_engine(),
            expire_on_commit=False,
        )

    return _session_factory


def get_guard_session_factory() -> async_sessionmaker[AsyncSession]:
    global _guard_engine, _guard_session_factory

    if _guard_session_factory is None:
        _guard_engine = create_async_engine(
            _database_url(),
            pool_pre_ping=True,
            pool_size=GUARD_CONNECTIONS,
            max_overflow=0,
            pool_timeout=3,
        )
        _guard_session_factory = async_sessionmaker(bind=_guard_engine, expire_on_commit=False)

    return _guard_session_factory


async def get_database_session() -> AsyncIterator[AsyncSession]:
    session_factory = get_session_factory()

    async with session_factory() as session:
        yield session


async def check_database() -> None:
    async with get_database_engine().connect() as connection:
        await connection.execute(text("SELECT 1"))


async def close_database() -> None:
    global _engine, _session_factory, _guard_engine, _guard_session_factory

    _session_factory = _guard_session_factory = None

    if _guard_engine is not None:
        await _guard_engine.dispose()
        _guard_engine = None

    if _engine is not None:
        await _engine.dispose()
        _engine = None
