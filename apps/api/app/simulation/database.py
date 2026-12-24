"""A private, throwaway PostgreSQL database for each simulated run.

Simulated payments never touch the product's own database.
"""

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

PREFIX: Final = "reclaimrail_sim_"
API_FOLDER: Final = Path(__file__).resolve().parents[2]


async def _administer(server: URL, statement: str) -> None:
    engine = create_async_engine(server, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def _migrate(url: URL) -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        *("-m", "alembic", "upgrade", "head"),
        cwd=API_FOLDER,
        env=os.environ | {"RECLAIMRAIL_DATABASE_URL": url.render_as_string(hide_password=False)},
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, errors = await process.communicate()
    if process.returncode:
        raise RuntimeError(f"Could not prepare the simulation database: {errors.decode()[-800:]}")


@asynccontextmanager
async def _temporary(server: URL, template: str | None = None) -> AsyncIterator[URL]:
    name = f"{PREFIX}{uuid4().hex[:16]}"
    await _administer(
        server, f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else "")
    )
    try:
        yield server.set(database=name)
    finally:
        await _administer(server, f'DROP DATABASE "{name}" WITH (FORCE)')


class SimulationDatabases:
    """Migrates once, then copies the empty result for every run."""

    def __init__(self, server_url: str) -> None:
        self._server = make_url(server_url)
        self._template: str | None = None

    @asynccontextmanager
    async def ready(self) -> AsyncIterator["SimulationDatabases"]:
        async with _temporary(self._server) as url:
            await _migrate(url)
            self._template = url.database
            yield self

    async def version(self) -> str:
        engine = create_async_engine(self._server)
        try:
            async with engine.connect() as connection:
                number = await connection.scalar(text("SHOW server_version_num"))
                return f"PostgreSQL {int(str(number)) // 10_000}"
        finally:
            await engine.dispose()

    @asynccontextmanager
    async def engine(self) -> AsyncIterator[AsyncEngine]:
        if self._template is None:
            raise RuntimeError("Use 'ready()' first")
        async with _temporary(self._server, self._template) as url:
            # The database is thrown away, so it need not survive a power cut.
            engine = create_async_engine(
                url, connect_args={"server_settings": {"synchronous_commit": "off"}}
            )
            try:
                yield engine
            finally:
                await engine.dispose()
