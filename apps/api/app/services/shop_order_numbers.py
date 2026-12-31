"""The shop's own order numbers of a purchase, for lists and searches. Nothing decides by them here.

A purchase can have several: the number that joined its orders, what the shop reported for an order,
and what a payment names.
"""

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    CompoundSelect,
    Select,
    String,
    case,
    cast,
    func,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, join

from app.db.models.order_registration import OrderRegistration, OrderRegistrationStatus
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseReferenceType
from app.integrations.razorpay.references import MAXIMUM_REFERENCE_LENGTH, normalize_reference

MAXIMUM_SEARCH_LENGTH: Final = MAXIMUM_REFERENCE_LENGTH


@dataclass(frozen=True, slots=True)
class ShopNumbers:
    # The shop of the purchase, if it is known.
    account_id: str | None = None
    # The number of the purchase itself first, then what the shop reported, then what a payment
    # names, and the oldest first among equals.
    numbers: tuple[str, ...] = ()


def _numbers(
    *, purchase_ids: Collection[UUID] | None = None, starting_with: str | None = None
) -> CompoundSelect[Any]:
    """Numbers with the purchase that they belong to after every join of orders."""
    member, root = aliased(Purchase), aliased(Purchase)

    def rows(
        source: Any,
        number: Any,
        *conditions: ColumnElement[bool],
        rank: ColumnElement[int],
        since: Any,
        account_id: Any,
    ) -> Select[Any]:
        query = (
            select(
                root.id.label("purchase_id"),
                number.label("number"),
                rank.label("rank"),
                since.label("since"),
            )
            .select_from(source)
            .join(root, root.id == func.coalesce(member.joined_into_id, member.id))
            .where(
                # A record of another shop that got in here gives its number to nobody.
                or_(root.account_id.is_(None), account_id.is_(None), account_id == root.account_id),
                *conditions,
            )
        )
        if purchase_ids is not None:
            query = query.where(
                or_(member.id.in_(purchase_ids), member.joined_into_id.in_(purchase_ids))
            )
        if starting_with is not None:
            query = query.where(number.istartswith(starting_with, autoescape=True))
        return query

    reference = member.provider_reference
    return union_all(
        rows(
            member,
            func.substr(reference, func.strpos(reference, ":") + 1, type_=String),
            member.reference_type == PurchaseReferenceType.MERCHANT.value,
            # What stays behind when a number moves to the purchase of a known shop is no number.
            reference != literal(":joined:") + cast(member.id, String),
            rank=case((member.id == root.id, 0), else_=1),
            since=member.created_at,
            account_id=member.account_id,
        ),
        rows(
            join(OrderRegistration, member, OrderRegistration.purchase_id == member.id),
            OrderRegistration.merchant_reference,
            # Only what Razorpay confirmed, and only for a purchase that is known to be this shop's.
            OrderRegistration.status == OrderRegistrationStatus.VERIFIED.value,
            root.account_id == OrderRegistration.account_id,
            rank=literal(2),
            since=OrderRegistration.verified_at,
            account_id=OrderRegistration.account_id,
        ),
        rows(
            join(PaymentAttempt, member, PaymentAttempt.purchase_id == member.id),
            PaymentAttempt.merchant_reference,
            PaymentAttempt.merchant_reference.is_not(None),
            rank=literal(3),
            since=PaymentAttempt.payment_created_at,
            account_id=PaymentAttempt.account_id,
        ),
    )


async def load_shop_numbers(
    session: AsyncSession, subjects: Select[Any]
) -> dict[UUID, ShopNumbers]:
    """Shop and numbers of each subject, in two queries. ``subjects``: at least key, purchase_id."""
    subject, asked_for, root = subjects.subquery(), aliased(Purchase), aliased(Purchase)
    asked = (
        (
            await session.execute(
                select(subject.c.key, root.id, root.account_id)
                .join(asked_for, asked_for.id == subject.c.purchase_id)
                .join(root, root.id == func.coalesce(asked_for.joined_into_id, asked_for.id))
            )
        )
        .tuples()
        .all()
    )
    if not asked:
        return {}
    found = _numbers(purchase_ids={root_id for _, root_id, _ in asked}).subquery()
    numbers: dict[UUID, dict[str, None]] = {}
    for root_id, number in (
        await session.execute(
            select(found.c.purchase_id, found.c.number).order_by(
                found.c.rank, found.c.since, found.c.number
            )
        )
    ).tuples():
        numbers.setdefault(root_id, {})[number] = None
    return {
        key: ShopNumbers(account_id, tuple(numbers.get(root_id, ())))
        for key, root_id, account_id in asked
    }


def purchases_with_number(starting_with: str) -> Select[tuple[UUID]]:
    """Purchases of which one number starts with this text, whatever its case. ``%``, ``_`` and
    the escape character are only letters here."""
    found = _numbers(starting_with=starting_with).subquery()
    return select(Purchase.id).where(
        func.coalesce(Purchase.joined_into_id, Purchase.id).in_(select(found.c.purchase_id))
    )


def purchases_of_shop(account_id: str) -> Select[tuple[UUID]]:
    root = aliased(Purchase)
    return (
        select(Purchase.id)
        .join(root, root.id == func.coalesce(Purchase.joined_into_id, Purchase.id))
        .where(root.account_id == account_id)
    )


def clean_search(text: str) -> str:
    """The text as numbers are stored: outer and repeated spaces do not count."""
    cleaned = normalize_reference(text)
    if cleaned is None or not cleaned.isprintable():
        raise ValueError("The order number to look for is not valid")
    return cleaned
