"""Emergency stops: an operator can pause recovery everywhere or for one account.

A stop blocks new links and messages. It never blocks the safety work: a link that
must be withdrawn is still withdrawn and a lost answer is still looked up.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.recovery_stop import RecoveryStop, RecoveryStopScope


class RecoveryStopConflictError(RuntimeError):
    pass


class RecoveryStopNotFoundError(LookupError):
    pass


def _text(value: str, *, name: str, maximum: int) -> str:
    normalized = " ".join(value.split())
    if not normalized or len(normalized) > maximum:
        raise ValueError(f"{name} must be between 1 and {maximum} characters")
    return normalized


def _require_timezone_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Recovery stop time must be timezone-aware")


async def load_active_stop_scopes(
    session: AsyncSession,
    *,
    account_id: str | None,
) -> tuple[str, ...]:
    """Stops that apply to one account. An unknown account is covered by any stop."""
    applies = (
        or_(RecoveryStop.account_id.is_(None), RecoveryStop.account_id == account_id)
        if account_id is not None
        else RecoveryStop.id.is_not(None)
    )
    scopes = await session.scalars(
        select(RecoveryStop.scope).where(RecoveryStop.released_at.is_(None), applies),
    )
    return tuple(sorted(set(scopes), reverse=True))


async def list_recovery_stops(
    session: AsyncSession,
    *,
    limit: int = 50,
) -> Sequence[RecoveryStop]:
    """Active stops first, then the most recent history."""
    result = await session.scalars(
        select(RecoveryStop)
        .order_by(
            RecoveryStop.released_at.desc().nulls_first(),
            RecoveryStop.activated_at.desc(),
        )
        .limit(limit),
    )
    return result.all()


async def activate_recovery_stop(
    session: AsyncSession,
    *,
    account_id: str | None,
    reason: str,
    activated_by: str,
    activated_at: datetime,
) -> RecoveryStop:
    _require_timezone_aware(activated_at)
    stop = RecoveryStop(
        id=uuid4(),
        scope=(RecoveryStopScope.GLOBAL if account_id is None else RecoveryStopScope.ACCOUNT).value,
        account_id=_text(account_id, name="Account ID", maximum=128) if account_id else None,
        reason=_text(reason, name="Stop reason", maximum=1000),
        activated_by=_text(activated_by, name="Operator ID", maximum=128),
        activated_at=activated_at,
    )
    try:
        async with session.begin_nested():
            session.add(stop)
            await session.flush()
    except IntegrityError as error:
        raise RecoveryStopConflictError("This stop is already active") from error
    return stop


async def release_recovery_stop(
    session: AsyncSession,
    *,
    stop_id: UUID,
    reason: str,
    released_by: str,
    released_at: datetime,
) -> RecoveryStop:
    _require_timezone_aware(released_at)
    stop = await session.scalar(
        select(RecoveryStop).where(RecoveryStop.id == stop_id).with_for_update(),
    )
    if stop is None:
        raise RecoveryStopNotFoundError(f"Recovery stop {stop_id} does not exist")
    if stop.released_at is not None:
        raise RecoveryStopConflictError("This stop was already released")
    stop.release_reason = _text(reason, name="Release reason", maximum=1000)
    stop.released_by = _text(released_by, name="Operator ID", maximum=128)
    stop.released_at = released_at
    await session.flush()
    return stop
