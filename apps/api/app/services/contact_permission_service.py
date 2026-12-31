"""Store and read whether a customer may be contacted about a purchase.

The shop says yes for one purchase in the Razorpay order. An operator records a "stop",
or a new yes. A stop also covers the person on every other purchase of the shop. The
person is recognised by a keyed fingerprint; the phone number or address is not kept.
"""

import hashlib
import hmac
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import Settings
from app.db.models.contact_permission import ContactPermission, ContactPermissionSource
from app.db.models.customer_message import CustomerMessage
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_lab import PaymentLabRun
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryAuditActor, RecoveryCase
from app.domain.customer_messages.claims import ReviewReason
from app.domain.recovery import (
    SUPPORTED_CHANNELS,
    ContactAnswer,
    ContactRefusal,
    RecoveryCaseStatus,
    RecoveryChannel,
    ReminderReason,
    contact_refusal,
)
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)

# Without permission recovery waits this long for it, then ends.
PERMISSION_WAIT: Final = timedelta(days=1)
SHOP_RECORDER: Final = "shop-order-note"
# Razorpay fills this in when the customer gave no address.
PLACEHOLDER_EMAILS: Final = frozenset({"void@razorpay.com"})
# The causes for which a message waits although it may say "stop". The other causes are about the
# payment: such a message was understood.
MAY_BE_A_STOP: Final = (
    ReviewReason.UNSURE_STOP.value,
    ReviewReason.NOT_UNDERSTOOD.value,
    ReviewReason.MODEL_GAVE_NO_ANSWER.value,
)


@dataclass(frozen=True, slots=True)
class ContactKey:
    """The secret behind contact fingerprints. ``key_id`` names it without revealing it."""

    secret: bytes

    @property
    def key_id(self) -> str:
        return hashlib.sha256(b"contact-key-id:" + self.secret).hexdigest()[:16]

    def fingerprint(self, kind: str, value: str) -> str:
        return hmac.new(self.secret, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()

    def __repr__(self) -> str:
        return f"ContactKey(key_id={self.key_id!r})"


@dataclass(frozen=True, slots=True, repr=False)
class Recipient:
    """Contact details read from Razorpay for one send. Never stored or logged."""

    phone: str | None = None
    email: str | None = None

    def fingerprints(self, key: ContactKey) -> tuple[str, ...]:
        phone, email = normalized_phone(self.phone), normalized_email(self.email)
        return tuple(
            key.fingerprint(kind, value)
            for kind, value in (("phone", phone), ("email", email))
            if value is not None
        )


def contact_key(settings: Settings) -> ContactKey | None:
    secret = settings.contact_fingerprint_key
    return ContactKey(secret.get_secret_value().encode()) if secret is not None else None


def normalized_phone(value: str | None) -> str | None:
    """One spelling per number. Ten digits are an Indian number, as Razorpay assumes."""
    text = (value or "").strip()
    digits = "".join(character for character in text if character.isdigit())
    if not text.startswith("+"):
        digits = digits.removeprefix("00") if digits.startswith("00") else digits.lstrip("0")
    if len(digits) == 10 and not text.startswith("+"):
        digits = f"91{digits}"
    return digits if 7 <= len(digits) <= 15 else None


def normalized_email(value: str | None) -> str | None:
    text = (value or "").strip().casefold()
    return text if "@" in text and text not in PLACEHOLDER_EMAILS else None


def _of_purchase(purchase_id: UUID) -> ColumnElement[bool]:
    """Answers given on any order that belongs to the purchase."""
    return ContactPermission.purchase_id.in_(
        select(Purchase.id).where(
            or_(Purchase.id == purchase_id, Purchase.joined_into_id == purchase_id),
        ),
    )


def _same_shop(account_id: str | None) -> ColumnElement[bool]:
    """A stop recorded without an account applies everywhere."""
    if account_id is None:
        return ContactPermission.sequence.is_not(None)
    return or_(ContactPermission.account_id.is_(None), ContactPermission.account_id == account_id)


def _answer(row: ContactPermission) -> ContactAnswer:
    return ContactAnswer(
        granted=row.decision == "granted",
        from_shop=row.source == ContactPermissionSource.SHOP_ORDER.value,
        channel=RecoveryChannel(row.channel) if row.channel is not None else None,
    )


async def _answers(
    session: AsyncSession, condition: ColumnElement[bool]
) -> list[ContactPermission]:
    rows = await session.scalars(
        select(ContactPermission).where(condition).order_by(ContactPermission.sequence),
    )
    return list(rows)


async def purchase_channels(
    session: AsyncSession,
    *,
    purchase_id: UUID | None,
    key: ContactKey | None,
) -> tuple[RecoveryChannel, ...]:
    """The channels this purchase's customer said yes to.

    Without a key a stop could not be recognised at the moment of sending, so the answer
    is nobody.
    """
    if key is None or purchase_id is None:
        return ()
    answers = [_answer(row) for row in await _answers(session, _of_purchase(purchase_id))]
    return tuple(
        channel
        for channel in SUPPORTED_CHANNELS
        if contact_refusal(channel, purchase_answers=answers) is None
    )


async def known_people(
    session: AsyncSession, purchase_id: UUID
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The customers of a purchase as its own steps know them: a key and its fingerprints."""
    rows = await session.execute(
        select(RecoveryAction.recipient_key_id, RecoveryAction.recipient_fingerprints)
        .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
        .where(
            RecoveryCase.purchase_id == purchase_id,
            RecoveryAction.recipient_key_id.is_not(None),
        )
    )
    found: dict[str, set[str]] = defaultdict(set)
    for key_id, fingerprints in rows.tuples():
        found[key_id or ""].update(fingerprints or ())
    return tuple((key_id, tuple(sorted(items))) for key_id, items in found.items() if items)


def written_by_one_of(
    *, account_id: str | None, people: Collection[tuple[str, Collection[str]]]
) -> ColumnElement[bool] | None:
    """The message of the query around it was written by one of these customers.

    It may have been sent about any purchase at the same shop. Its customer is known only by the
    fingerprints that our own steps for that purchase stored. A shop that is not known, another key
    or nothing stored proves nothing (None): then such a message holds only its own purchase.
    """
    same = [
        and_(
            RecoveryAction.recipient_key_id == key_id,
            RecoveryAction.recipient_fingerprints.overlap(list(fingerprints)),
        )
        for key_id, fingerprints in people
        if fingerprints
    ]
    if account_id is None or not same:
        return None
    about = aliased(Purchase)
    return and_(
        CustomerMessage.account_id == account_id,
        exists()
        .where(
            about.id == CustomerMessage.purchase_id,
            # A joined order keeps its messages. Its cases belong to the purchase, once the join
            # is settled.
            RecoveryCase.purchase_id.in_((about.id, about.joined_into_id)),
            RecoveryAction.recovery_case_id == RecoveryCase.id,
            or_(*same),
        )
        .correlate(CustomerMessage),
    )


async def possible_stop_waits(
    session: AsyncSession,
    *,
    account_id: str | None,
    people: Collection[tuple[str, Collection[str]]],
) -> bool:
    """A message of one of these customers may be a stop, and no person has read it (T-154)."""
    theirs = written_by_one_of(account_id=account_id, people=people)
    if theirs is None:
        return False
    return bool(
        await session.scalar(
            select(
                exists().where(
                    func.cardinality(CustomerMessage.review_reasons) > 0,
                    CustomerMessage.resolved_at.is_(None),
                    CustomerMessage.review_reasons.overlap(list(MAY_BE_A_STOP)),
                    theirs,
                )
            )
        )
    )


async def person_refusal(
    session: AsyncSession,
    *,
    recipient: Recipient,
    account_id: str | None,
    channel: RecoveryChannel,
    key: ContactKey | None,
) -> ContactRefusal | None:
    """Whether this person asked the shop to stop, or may have, on this purchase or any other.

    For a caller that cannot wait until a message was read. A step that can wait asks
    ``person_stop`` and gets the unread message from the limits of the purchase.
    """
    stop = await person_stop(
        session, recipient=recipient, account_id=account_id, channel=channel, key=key
    )
    if stop is None and key is not None:
        people = ((key.key_id, recipient.fingerprints(key)),)
        if await possible_stop_waits(session, account_id=account_id, people=people):
            return ContactRefusal.CANNOT_CHECK
    return stop


async def person_stop(
    session: AsyncSession,
    *,
    recipient: Recipient,
    account_id: str | None,
    channel: RecoveryChannel,
    key: ContactKey | None,
) -> ContactRefusal | None:
    """Whether this person asked the shop to stop, on this purchase or any other."""
    return await stop_of(
        session,
        fingerprints=recipient.fingerprints(key) if key is not None else (),
        account_id=account_id,
        channel=channel,
        key=key,
    )


async def stop_of(
    session: AsyncSession,
    *,
    fingerprints: Sequence[str],
    account_id: str | None,
    channel: RecoveryChannel,
    key: ContactKey | None,
) -> ContactRefusal | None:
    """The same for somebody who is known only by the fingerprints of an earlier step."""
    people = ContactPermission.contact_fingerprint.is_not(None)
    other_key = ContactPermission.fingerprint_key_id != key.key_id if key is not None else people
    unmatched = await session.scalar(
        select(
            exists().where(
                people,
                _same_shop(account_id),
                other_key,
                ContactPermission.decision == "withdrawn",
            ),
        ),
    )
    if unmatched:
        # A stop made with another key may be this person's. Nobody is contacted.
        return ContactRefusal.CANNOT_CHECK
    if key is None:
        return None
    if not fingerprints:
        return ContactRefusal.CANNOT_CHECK
    by_person: dict[str, list[ContactAnswer]] = defaultdict(list)
    for row in await _answers(
        session,
        and_(ContactPermission.contact_fingerprint.in_(fingerprints), _same_shop(account_id)),
    ):
        by_person[row.contact_fingerprint or ""].append(_answer(row))
    return contact_refusal(
        channel,
        purchase_answers=(ContactAnswer(granted=True, from_shop=False),),
        person_answers=by_person.values(),
    )


async def belongs_to_payment_lab(session: AsyncSession, attempt: PaymentAttempt) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    or_(
                        PaymentLabRun.payment_attempt_id == attempt.id,
                        and_(
                            PaymentLabRun.provider_order_id.is_not(None),
                            PaymentLabRun.provider_order_id == attempt.provider_order_id,
                        ),
                    ),
                ),
            ),
        ),
    )


async def current_contact_refusal(
    session: AsyncSession,
    *,
    recovery_case: RecoveryCase,
    attempt: PaymentAttempt,
    channel: RecoveryChannel,
    key: ContactKey | None,
    recipient: Recipient | None = None,
) -> ContactRefusal | None:
    """Read the stored answers again. A send passes the recipient, planning cannot.

    A Payment Lab run has its own recorded consent, kept on the case. Everything else
    needs a yes for the purchase. A person's stop counts for both.
    """
    if await belongs_to_payment_lab(session, attempt):
        if not recovery_case.customer_contact_allowed:
            return ContactRefusal.NOT_GIVEN
    elif key is None:
        return ContactRefusal.CANNOT_CHECK
    elif recovery_case.purchase_id is None:
        return ContactRefusal.NOT_GIVEN
    else:
        answers = await _answers(session, _of_purchase(recovery_case.purchase_id))
        refusal = contact_refusal(channel, purchase_answers=[_answer(row) for row in answers])
        if refusal is not None:
            return refusal
    if recipient is None:
        return None
    return await person_stop(
        session,
        recipient=recipient,
        account_id=attempt.account_id,
        channel=channel,
        key=key,
    )


async def record_shop_permission(
    session: AsyncSession,
    *,
    order_purchase_id: UUID,
    account_id: str | None,
    order_id: str,
    channels: tuple[RecoveryChannel, ...],
    recorded_at: datetime,
) -> None:
    """Save the yes a shop wrote in its order, once per channel."""
    if not channels:
        return
    await session.execute(
        insert(ContactPermission)
        .values(
            [
                {
                    "account_id": account_id,
                    "purchase_id": order_purchase_id,
                    "channel": channel.value,
                    "decision": "granted",
                    "source": ContactPermissionSource.SHOP_ORDER.value,
                    "evidence": f"Razorpay order {order_id}",
                    "recorded_by": SHOP_RECORDER,
                    "recorded_at": recorded_at,
                }
                for channel in channels
            ],
        )
        .on_conflict_do_nothing(),
    )


def waits_for_permission() -> ColumnElement[bool]:
    """Recovery that did nothing yet because the customer may not be contacted."""
    return and_(
        RecoveryCase.status == RecoveryCaseStatus.WAITING.value,
        RecoveryCase.next_action_at.is_(None),
        RecoveryCase.customer_contact_allowed.is_(False),
        RecoveryCase.last_customer_contact_at.is_(None),
        RecoveryCase.active_payment_link_id.is_(None),
        RecoveryCase.link_withdrawal_reason.is_(None),
    )


def permission_was_given() -> ColumnElement[bool]:
    """The case's purchase has a yes that counts. Mirrors ``contact_refusal`` in SQL."""
    yes, stop = aliased(ContactPermission), aliased(ContactPermission)
    orders = select(Purchase.id).where(
        or_(
            Purchase.id == RecoveryCase.purchase_id,
            Purchase.joined_into_id == RecoveryCase.purchase_id,
        ),
    )
    orders = orders.correlate(RecoveryCase)
    return exists().where(
        yes.purchase_id.in_(orders),
        yes.decision == "granted",
        ~exists().where(
            stop.purchase_id.in_(orders),
            stop.decision == "withdrawn",
            or_(
                stop.sequence > yes.sequence,
                yes.source == ContactPermissionSource.SHOP_ORDER.value,
            ),
        ),
    )


class ContactAnswerError(ValueError):
    pass


async def _save_answer(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    account_id: str | None,
    cases: Sequence[RecoveryCase],
    granted: bool,
    covered: str | None,
    source: ContactPermissionSource,
    evidence: str,
    recorded_by: str,
    recorded_at: datetime,
) -> bool:
    """Save one answer. The caller holds the cases and the purchase.

    Returns whether it also covers the people who got a message about the purchase.
    """

    def answer(**subject: object) -> ContactPermission:
        return ContactPermission(
            account_id=account_id,
            channel=covered,
            decision="granted" if granted else "withdrawn",
            source=source.value,
            evidence=evidence,
            recorded_by=recorded_by,
            recorded_at=recorded_at,
            **subject,
        )

    session.add(answer(purchase_id=purchase_id))
    people: set[tuple[str, str]] = set()
    for fingerprints, key_id in (
        await session.execute(
            select(RecoveryAction.recipient_fingerprints, RecoveryAction.recipient_key_id).where(
                RecoveryAction.recovery_case_id.in_([item.id for item in cases]),
                RecoveryAction.recipient_key_id.is_not(None),
                # A message that was held back names its customer too, but never reached them. A yes
                # does not cover them then. A stop always does.
                true() if not granted else RecoveryAction.delivery_started_at.is_not(None),
            ),
        )
    ).tuples():
        people.update((fingerprint, key_id or "") for fingerprint in fingerprints or ())
    session.add_all(
        answer(contact_fingerprint=fingerprint, fingerprint_key_id=key_id)
        for fingerprint, key_id in sorted(people)
    )
    for item in cases:
        if item.status in TERMINAL_CASE_STATUS_VALUES:
            continue
        item.customer_contact_allowed = granted
        item.version += 1
        if not granted and item.reminder_status == "waiting":
            item.reminder_status = "skipped"
            item.reminder_due_at = None
            item.reminder_reason = ReminderReason.PERMISSION_WITHDRAWN.value
        if (
            granted
            and item.status == RecoveryCaseStatus.WAITING.value
            and item.next_action_at is None
            and item.last_customer_contact_at is None
            and item.link_withdrawal_reason is None
        ):
            item.next_action_at = recorded_at
    return bool(people)


async def record_customer_stop(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    account_id: str,
    cases: Sequence[RecoveryCase],
    message_id: UUID,
    recorded_at: datetime,
    recorded_by: str = "shop-message",
) -> bool:
    """Save a stop the customer wrote to the shop. A message can stop contact, never allow it.

    ``recorded_by``: the person who read it, where the written rules did not see the stop."""
    return await _save_answer(
        session,
        purchase_id=purchase_id,
        account_id=account_id,
        cases=cases,
        granted=False,
        covered=None,
        source=ContactPermissionSource.CUSTOMER_MESSAGE,
        evidence=f"Customer message {message_id}",
        recorded_by=recorded_by,
        recorded_at=recorded_at,
    )


async def record_operator_answer(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    granted: bool,
    channel: RecoveryChannel | None,
    operator_id: str,
    reason: str,
    recorded_at: datetime,
    key: ContactKey | None,
) -> None:
    """Save what a customer told the shop. A stop takes effect at once.

    Everyone who received a message about the purchase is covered too, on all purchases.
    """
    if recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
        raise ValueError("The time of an answer must be timezone-aware")
    operator, evidence = " ".join(operator_id.split()), " ".join(reason.split())
    if not 1 <= len(operator) <= 128 or not 3 <= len(evidence) <= 1000:
        raise ContactAnswerError("An operator name and a reason are needed")
    if granted and channel is None:
        raise ContactAnswerError("A yes needs the channel the customer agreed to")
    if granted and key is None:
        raise ContactAnswerError("Set the contact fingerprint key before recording a yes")

    purchase_id = await session.scalar(
        select(RecoveryCase.purchase_id).where(RecoveryCase.id == recovery_case_id),
    )
    if purchase_id is None:
        raise LookupError(f"Recovery case {recovery_case_id} has no purchase")
    # Locks in the order every other path uses: cases first, then the purchase.
    cases = {
        item.id: item
        for item in await session.scalars(
            select(RecoveryCase)
            .where(RecoveryCase.purchase_id == purchase_id)
            .order_by(RecoveryCase.id)
            .with_for_update(),
        )
    }
    recovery_case = cases.get(recovery_case_id)
    if recovery_case is None:
        raise ContactAnswerError("The orders of this purchase are being joined. Try again")
    attempt = await session.get_one(PaymentAttempt, recovery_case.payment_attempt_id)
    if granted and await belongs_to_payment_lab(session, attempt):
        raise ContactAnswerError("Payment Lab consent is given when the run starts")
    await session.scalar(select(Purchase.id).where(Purchase.id == purchase_id).with_for_update())

    # A stop always covers every channel.
    covered = channel.value if granted and channel is not None else None
    covers_people = await _save_answer(
        session,
        purchase_id=purchase_id,
        account_id=attempt.account_id,
        cases=list(cases.values()),
        granted=granted,
        covered=covered,
        source=ContactPermissionSource.OPERATOR,
        evidence=evidence,
        recorded_by=operator,
        recorded_at=recorded_at,
    )
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="contact.permission.granted" if granted else "contact.permission.withdrawn",
            actor_type=RecoveryAuditActor.OPERATOR,
            event_data={
                "channel": covered,
                "operator_id": operator,
                "reason": evidence,
                "covers_other_purchases": covers_people,
            },
            occurred_at=recorded_at,
        ),
    )


async def newer_yes(session: AsyncSession, *, purchase_ids: Collection[UUID]) -> bool:
    """A person recorded a yes after the last stop for this purchase."""
    newest = await session.scalar(
        select(ContactPermission.decision)
        .where(
            ContactPermission.purchase_id.in_(purchase_ids),
            # The yes of an order never outweighs a stop.
            ContactPermission.source != ContactPermissionSource.SHOP_ORDER.value,
        )
        .order_by(ContactPermission.sequence.desc())
        .limit(1)
    )
    return newest == "granted"


async def permission_history(
    session: AsyncSession, *, purchase_id: UUID
) -> list[ContactPermission]:
    """Every answer for the purchase, newest first, for the case page."""
    return list(reversed(await _answers(session, _of_purchase(purchase_id))))
