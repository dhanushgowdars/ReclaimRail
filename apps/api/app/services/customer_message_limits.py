"""How many messages and AI calls one purchase, one shop and one provider may use on a UTC day.

One statement checks and counts, so workers that run side by side cannot pass a limit together.
Counters are rows in the database: a restart forgets nothing. Every caller takes them last, after
cases, purchases, messages and jobs, and in the order purchase, shop, provider.

A "customer" is one purchase, with all its orders. The shop sends no name or number, so the same
person in two purchases cannot be recognised; the limit of the shop covers that.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.customer_message import CustomerMessageUsage

KEEP_USAGE: Final = timedelta(days=35)


@dataclass(frozen=True, slots=True)
class MessageLimits:
    """For one UTC day."""

    messages_per_purchase: int = 20
    messages_per_shop: int = 5_000
    ai_calls_per_purchase: int = 6
    ai_calls_per_shop: int = 60
    ai_tokens_per_shop: int = 120_000
    ai_calls_per_provider: int = 90
    ai_tokens_per_provider: int = 180_000


def limits_from(settings: Settings) -> MessageLimits:
    return MessageLimits(
        messages_per_purchase=settings.customer_message_daily_limit_per_purchase,
        messages_per_shop=settings.customer_message_daily_limit_per_shop,
        ai_calls_per_purchase=settings.customer_message_ai_daily_calls_per_purchase,
        ai_calls_per_shop=settings.customer_message_ai_daily_calls_per_shop,
        ai_tokens_per_shop=settings.customer_message_ai_daily_tokens_per_shop,
        ai_calls_per_provider=settings.customer_message_ai_daily_calls_per_provider,
        ai_tokens_per_provider=settings.customer_message_ai_daily_tokens_per_provider,
    )


@dataclass(frozen=True, slots=True)
class Use:
    scope: Literal["purchase", "shop", "provider"]
    subject: str
    what: Literal["messages", "ai_calls", "ai_tokens", "guard_questions"]
    limit: int = field(compare=False)
    amount: int = field(default=1, compare=False)

    @property
    def name(self) -> str:
        return f"{self.scope}_{self.what}"


def utc_day(moment: datetime) -> date:
    return moment.astimezone(UTC).date()


def next_utc_day(moment: datetime) -> datetime:
    return datetime.combine(utc_day(moment) + timedelta(days=1), time(), UTC)


def message_uses(limits: MessageLimits, *, purchase_id: UUID, account_id: str) -> tuple[Use, ...]:
    return (
        Use("purchase", str(purchase_id), "messages", limits.messages_per_purchase),
        Use("shop", account_id, "messages", limits.messages_per_shop),
    )


def ai_uses(
    limits: MessageLimits, *, purchase_id: UUID, account_id: str, provider: str, tokens: int
) -> tuple[Use, ...]:
    return (
        Use("purchase", str(purchase_id), "ai_calls", limits.ai_calls_per_purchase),
        Use("shop", account_id, "ai_calls", limits.ai_calls_per_shop),
        Use("shop", account_id, "ai_tokens", limits.ai_tokens_per_shop, tokens),
        Use("provider", provider, "ai_calls", limits.ai_calls_per_provider),
        Use("provider", provider, "ai_tokens", limits.ai_tokens_per_provider, tokens),
    )


async def take(session: AsyncSession, uses: Sequence[Use], *, at: datetime) -> Use | None:
    """Count all of them, or none and return the first that does not fit."""
    usage = CustomerMessageUsage
    savepoint = await session.begin_nested()
    for use in uses:
        fits = use.amount <= use.limit and await session.scalar(
            insert(usage)
            .values(
                scope=use.scope,
                subject=use.subject,
                what=use.what,
                day=utc_day(at),
                used=use.amount,
            )
            .on_conflict_do_update(
                index_elements=[usage.scope, usage.subject, usage.what, usage.day],
                set_={"used": usage.used + use.amount},
                where=usage.used + use.amount <= use.limit,
            )
            .returning(usage.used),
        )
        if not fits:
            await savepoint.rollback()
            return use
    await savepoint.commit()
    return None


async def correct_tokens(
    session: AsyncSession,
    *,
    account_id: str,
    provider: str,
    reserved: int,
    used: int,
    taken_at: datetime,
) -> None:
    """Replace the reserved tokens by the used ones. Without a report the reservation stays."""
    usage = CustomerMessageUsage
    for scope, subject in (("shop", account_id), ("provider", provider)):
        await session.execute(
            update(usage)
            .where(
                usage.scope == scope,
                usage.subject == subject,
                usage.what == "ai_tokens",
                usage.day == utc_day(taken_at),
            )
            .values(used=func.greatest(0, usage.used - reserved + used)),
        )


async def forget_old_usage(session_factory: async_sessionmaker[AsyncSession], now: datetime) -> int:
    async with session_factory.begin() as session:
        gone = await session.scalars(
            delete(CustomerMessageUsage)
            .where(CustomerMessageUsage.day < utc_day(now - KEEP_USAGE))
            .returning(CustomerMessageUsage.used),
        )
        return len(gone.all())
