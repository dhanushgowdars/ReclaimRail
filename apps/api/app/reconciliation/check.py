"""Runs the check for one purchase or for the next page of purchases. It never writes."""

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from app.reconciliation.compare import TIME_TO_SETTLE, PurchaseCheck, check_facts, could_not_check
from app.reconciliation.records import Facts, load_facts, next_purchases, root_of_purchase

LOGGER = logging.getLogger("reclaimrail.reconciliation")


@dataclass(frozen=True, slots=True)
class PageOfPurchases:
    checks: tuple[PurchaseCheck, ...]
    # Where the next page begins. None: this was the last one.
    next_after: UUID | None


@asynccontextmanager
async def read_only(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncConnection]:
    """One moment of the database, and PostgreSQL itself refuses every change."""
    async with session_factory() as session:
        yield await session.connection(
            execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
        )


def _verdict(facts: Facts, checked_at: datetime, time_to_settle: timedelta) -> PurchaseCheck:
    """One purchase that breaks the check must not hide the others, and is never called right."""
    try:
        return check_facts(facts, checked_at=checked_at, time_to_settle=time_to_settle)
    except Exception as error:
        LOGGER.exception("The money of purchase %s could not be checked", facts.stored.root["id"])
        return could_not_check(facts, type(error).__name__)


async def _check(
    connection: AsyncConnection,
    roots: Sequence[UUID],
    *,
    checked_at: datetime,
    time_to_settle: timedelta,
) -> tuple[PurchaseCheck, ...]:
    if checked_at.tzinfo is None:
        raise ValueError("The time of the check must be timezone-aware")
    if not roots:
        return ()
    return tuple(
        _verdict(facts, checked_at, time_to_settle) for facts in await load_facts(connection, roots)
    )


async def check_page(
    connection: AsyncConnection,
    *,
    checked_at: datetime,
    account_id: str | None = None,
    after: UUID | None = None,
    size: int = 200,
    time_to_settle: timedelta = TIME_TO_SETTLE,
) -> PageOfPurchases:
    roots = await next_purchases(connection, account_id=account_id, after=after, size=size)
    checks = await _check(connection, roots, checked_at=checked_at, time_to_settle=time_to_settle)
    return PageOfPurchases(checks, roots[-1] if len(roots) == size else None)


async def check_purchase(
    connection: AsyncConnection,
    purchase_id: UUID,
    *,
    checked_at: datetime,
    time_to_settle: timedelta = TIME_TO_SETTLE,
) -> PurchaseCheck | None:
    """An order that was joined is answered with its whole purchase. None: there is none."""
    root_id = await root_of_purchase(connection, purchase_id)
    found = await _check(
        connection,
        [root_id] if root_id is not None else [],
        checked_at=checked_at,
        time_to_settle=time_to_settle,
    )
    return found[0] if found else None
