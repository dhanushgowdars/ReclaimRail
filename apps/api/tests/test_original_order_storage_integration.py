"""Addresses, credits and messages in PostgreSQL. Made-up payments, no call to Razorpay.

Nothing in the product writes these tables yet. The tests write them directly and show what the
database itself refuses, whatever the code above it does.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.models.order_registration import OrderRegistration
from app.db.models.original_order import (
    RESUME_ACTION,
    CreditRoute,
    DeliveryKind,
    DeliveryStatus,
    MerchantDelivery,
    RecoveryCredit,
    ResumeSession,
)
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryActionStatus
from app.db.models.recovery_outcome import RecoveryOutcome
from app.domain.recovery.models import RecoveryActionType
from app.domain.recovery.original_order import (
    AddressState,
    CloseReason,
    address_token,
    address_token_hash,
    may_change,
)
from app.domain.recovery.outcomes import RecoveryOutcomeAttribution
from app.domain.recovery.shop_messages import (
    Credit,
    RecoveryIntent,
    body_again,
    message_body,
    stored_message,
)
from app.services.purchase_service import settle_purchase_join
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_safe_core_integration import ledger

KEY = "k" * 32
OPENED, REPORTED, ENDED = at(1450), at(1455), at(1501)
MADE, EXPIRES = at(1441), at(1501)

REFUSED = {"blocked": "block", "escalated": "escalate", "stopped": "stop"}


@dataclass
class Kit:
    """An unpaid purchase whose case has an action on the original order that nobody can run."""

    shop: Shop
    case_id: UUID
    purchase_id: UUID
    action_id: UUID
    steps: list[UUID] = field(default_factory=list)

    async def add(self, *rows: object) -> None:
        async with self.shop.sessions.begin() as session:
            for row in rows:
                session.add(row)
                await session.flush()

    async def another_action(self) -> UUID:
        async with self.shop.sessions.begin() as session:
            action = await add_action(session, self.case_id)
        return action

    def address(self, **changes: Any) -> ResumeSession:
        session_id = uuid4()
        values: dict[str, Any] = {
            "id": session_id,
            "token_sha256": address_token_hash(address_token(KEY, session_id)),
            "purchase_id": self.purchase_id,
            "recovery_case_id": self.case_id,
            "recovery_action_id": self.action_id,
            "provider": "razorpay",
            "account_id": self.shop.account_id,
            "provider_order_id": self.shop.order_id,
            "amount_minor": AMOUNT,
            "currency": "INR",
            "created_at": MADE,
            "expires_at": EXPIRES,
        }
        return ResumeSession(**values | changes)

    async def opened(self, **later: Any) -> ResumeSession:
        address = self.address()
        await self.add(address)
        await self.change(address.id, state="opened", opened_at=OPENED)
        if later:
            await self.change(address.id, **later)
        return address

    async def change(self, address_id: UUID, **values: Any) -> None:
        async with self.shop.sessions.begin() as session:
            await session.execute(
                update(ResumeSession).where(ResumeSession.id == address_id).values(**values)
            )

    def credit(self, address: ResumeSession, payment: str = "b", **changes: Any) -> RecoveryCredit:
        values: dict[str, Any] = {
            "purchase_id": self.purchase_id,
            "provider": "razorpay",
            "provider_payment_id": self.shop.payment_id(payment),
            "recovery_case_id": self.case_id,
            "recovery_action_id": address.recovery_action_id,
            "route": CreditRoute.ORIGINAL_ORDER.value,
            "basis": Credit.PAID_WHILE_ADDRESS_OPEN.value,
            "resume_session_id": address.id,
            "amount_minor": AMOUNT,
            "currency": "INR",
            "credited_at": at(1460),
        }
        return RecoveryCredit(**values | changes)

    def intent(self, address: ResumeSession, sequence: int = 1) -> RecoveryIntent:
        return RecoveryIntent(
            event_id=uuid4(),
            sequence=sequence,
            created_at=MADE,
            purchase_number="A-1042",
            order_id=self.shop.order_id,
            amount_minor=AMOUNT,
            currency="INR",
            pay_url=f"https://pay.example/r/{address_token(KEY, address.id)}",
            pay_until=EXPIRES,
        )

    def delivery(
        self, address: ResumeSession, sequence: int = 1, **changes: Any
    ) -> MerchantDelivery:
        intent = self.intent(address, sequence)
        content, sha256 = stored_message(intent)
        values: dict[str, Any] = {
            "id": intent.event_id,
            "idempotency_key": f"intent:{address.id}",
            "kind": intent.type,
            "account_id": self.shop.account_id,
            "purchase_id": self.purchase_id,
            "resume_session_id": address.id,
            "sequence": sequence,
            "message": content,
            "body_sha256": sha256,
            "created_at": MADE,
            "next_attempt_at": MADE,
        }
        return MerchantDelivery(**values | changes)

    async def count(self, model: type[Any]) -> int:
        async with self.shop.sessions() as session:
            return len(
                (
                    await session.execute(
                        select(model.id).where(model.purchase_id == self.purchase_id)
                    )
                ).all()
            )


async def add_action(session: Any, case_id: UUID) -> UUID:
    planned = (
        (
            await session.execute(
                select(RecoveryAction)
                .where(RecoveryAction.recovery_case_id == case_id)
                .order_by(RecoveryAction.sequence_number.desc())
            )
        )
        .scalars()
        .first()
    )
    action = RecoveryAction(
        **{
            column.key: getattr(planned, column.key)
            for column in RecoveryAction.__table__.columns
            if column.key not in {"created_at", "updated_at"}
        }
        | {
            "id": uuid4(),
            "sequence_number": planned.sequence_number + 1,
            "idempotency_key": f"resume:{uuid4()}",
            "action_type": RESUME_ACTION,
            "status": "blocked",
            "policy_outcome": "block",
            "policy_guardrails": ["not_built_yet"],
            "amount_minor": AMOUNT,
            "currency": "INR",
        }
    )
    session.add(action)
    await session.flush()
    return action.id


@pytest_asyncio.fixture
async def kit(shop: Shop) -> AsyncIterator[Kit]:
    case_id = await shop.failed_case()
    await shop.plan(case_id)
    purchase = await shop.purchase()
    async with shop.sessions.begin() as session:
        session.add(
            OrderRegistration(
                provider="razorpay",
                account_id=shop.account_id,
                provider_order_id=shop.order_id,
                merchant_reference="A-1042",
                amount_minor=AMOUNT,
                currency="INR",
                status="verified",
                purchase_id=purchase.id,
                registered_at=at(0),
                verified_at=at(0),
                payments_checked_at=at(0),
                checking_since=at(0),
                updated_at=at(0),
            )
        )
        action_id = await add_action(session, case_id)
    yield Kit(shop, case_id, purchase.id, action_id)


# The action stays locked until M3-03 (T-41)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [status.value for status in RecoveryActionStatus])
async def test_an_action_on_the_original_order_can_be_refused_but_never_run(
    kit: Kit, status: str
) -> None:
    async def move() -> None:
        async with kit.shop.sessions.begin() as session:
            await session.execute(
                update(RecoveryAction)
                .where(RecoveryAction.id == kit.action_id)
                .values(status=status, policy_outcome=REFUSED.get(status, "allow"))
            )

    if status in REFUSED:
        await move()
    else:
        with pytest.raises(IntegrityError, match="original_order_locked|_completion"):
            await move()


def test_no_planner_or_model_can_name_the_action_yet() -> None:
    assert RESUME_ACTION not in {action.value for action in RecoveryActionType}


# Addresses


@pytest.mark.asyncio
async def test_only_the_hash_of_an_address_is_stored(kit: Kit) -> None:
    address = kit.address()
    delivery = kit.delivery(address)
    await kit.add(address, delivery)
    token = address_token(KEY, address.id)

    async with kit.shop.sessions() as session:
        for table in ("resume_sessions", "merchant_deliveries"):
            rows = (await session.execute(text(f"SELECT {table}::text FROM {table}"))).scalars()  # noqa: S608
            assert not [row for row in rows if token in row]
        found = await session.scalar(
            select(ResumeSession.id).where(ResumeSession.token_sha256 == address_token_hash(token))
        )
    assert found == address.id
    with pytest.raises(DBAPIError):
        await kit.add(kit.address(recovery_action_id=uuid4(), token_sha256=token))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "refused_by"),
    [
        ({"state": "opened", "opened_at": OPENED}, "A new address"),
        ({"amount_minor": AMOUNT - 1}, "No unpaid purchase"),
        ({"provider_order_id": "order_never_reported"}, "No unpaid purchase"),
        ({"account_id": "acc_someone_else"}, "No unpaid purchase"),
        ({"expires_at": MADE}, "_lifetime"),
        ({"expires_at": MADE + timedelta(days=1, seconds=1)}, "_lifetime"),
    ],
)
async def test_an_address_fits_its_purchase_order_and_amount(
    kit: Kit, changes: dict[str, Any], refused_by: str
) -> None:
    with pytest.raises(IntegrityError, match=refused_by):
        await kit.add(kit.address(**changes))


@pytest.mark.asyncio
async def test_no_address_for_an_order_that_is_paid_unchecked_or_of_another_purchase(
    kit: Kit,
) -> None:
    order = OrderRegistration.provider_order_id == kit.shop.order_id

    async def registration(**values: Any) -> None:
        async with kit.shop.sessions.begin() as session:
            await session.execute(update(OrderRegistration).where(order).values(**values))

    await registration(payments_checked_at=None)
    with pytest.raises(IntegrityError, match="checked order"):
        await kit.add(kit.address())

    other = Purchase(
        provider="razorpay",
        account_id=kit.shop.account_id,
        reference_type="order",
        provider_reference=f"order_other_{kit.shop.order_id[-20:]}",
        amount_minor=AMOUNT,
        currency="INR",
        status="unpaid",
    )
    await kit.add(other)
    await registration(payments_checked_at=at(0), purchase_id=other.id)
    with pytest.raises(IntegrityError, match="checked order"):
        await kit.add(kit.address())

    await registration(purchase_id=kit.purchase_id)
    await kit.shop.webhook("b", "captured", 1442)
    with pytest.raises(IntegrityError, match="No unpaid purchase"):
        await kit.add(kit.address())


@pytest.mark.asyncio
async def test_an_address_waits_for_a_payment_that_is_being_stored(kit: Kit) -> None:
    async with kit.shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.id == kit.purchase_id)
            .values(status="paid", paid_at=at(1442), paid_source="customer_payment")
        )
        made = asyncio.create_task(kit.add(kit.address()))
        await asyncio.sleep(0.3)
        assert not made.done()
    with pytest.raises(IntegrityError, match="No unpaid purchase"):
        await made


@pytest.mark.asyncio
async def test_two_workers_make_one_address_and_one_message(kit: Kit) -> None:
    async def work() -> None:
        address = kit.address()
        await kit.add(address, kit.delivery(address))

    done = await asyncio.gather(work(), work(), work(), return_exceptions=True)
    assert [type(item) for item in done if item is not None] == [IntegrityError, IntegrityError]
    assert (await kit.count(ResumeSession), await kit.count(MerchantDelivery)) == (1, 1)


@pytest.mark.asyncio
async def test_a_second_action_gets_no_address_while_one_is_live(kit: Kit) -> None:
    first = kit.address()
    await kit.add(first)
    second = await kit.another_action()
    with pytest.raises(IntegrityError, match="live_"):
        await kit.add(kit.address(recovery_action_id=second))
    await kit.change(first.id, state="closed", ended_at=OPENED, close_reason="needs_person")
    await kit.add(kit.address(recovery_action_id=second))


@pytest.mark.asyncio
async def test_a_crash_before_the_end_leaves_nothing_and_the_repeat_works(kit: Kit) -> None:
    async def crash() -> None:
        async with kit.shop.sessions.begin() as session:
            address = kit.address()
            session.add(address)
            await session.flush()
            session.add(kit.delivery(address))
            await session.flush()
            raise ConnectionError("the worker is gone")

    with pytest.raises(ConnectionError):
        await crash()
    assert (await kit.count(ResumeSession), await kit.count(MerchantDelivery)) == (0, 0)
    address = kit.address()
    await kit.add(address, kit.delivery(address))


FACTS: dict[AddressState, dict[str, Any]] = {
    AddressState.READY: {},
    AddressState.OPENED: {"opened_at": OPENED},
    AddressState.PAYMENT_REPORTED: {
        "opened_at": OPENED,
        "payment_reported_at": REPORTED,
        "reported_payment_id": "pay_said",
    },
    AddressState.PAID: {"opened_at": OPENED, "paid_at": REPORTED, "paid_payment_id": "pay_real"},
    AddressState.CLOSED: {"ended_at": REPORTED, "close_reason": "newer_order"},
    AddressState.EXPIRED: {"ended_at": ENDED},
}
WAYS: list[tuple[Sequence[AddressState], bool]] = [
    ((AddressState.READY,), False),
    ((AddressState.OPENED,), True),
    ((AddressState.OPENED, AddressState.PAYMENT_REPORTED), True),
    ((AddressState.OPENED, AddressState.PAID), True),
    ((AddressState.CLOSED,), False),
    ((AddressState.OPENED, AddressState.CLOSED), True),
    ((AddressState.EXPIRED,), False),
    ((AddressState.OPENED, AddressState.EXPIRED), True),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("way", "was_opened"), WAYS)
async def test_the_database_allows_exactly_the_changes_of_the_contract(
    kit: Kit, way: Sequence[AddressState], was_opened: bool
) -> None:
    address = kit.address()
    await kit.add(address)
    for state in way:
        if state is not AddressState.READY:
            await kit.change(address.id, state=state.value, **FACTS[state])
    for new in AddressState:
        if new is way[-1]:
            continue
        allowed = True
        async with kit.shop.sessions() as session:
            try:
                # Everything that the new state needs is given, so only the change is judged.
                kept = (await session.get_one(ResumeSession, address.id)).__dict__
                facts = {
                    name: value for name, value in FACTS[new].items() if kept.get(name) is None
                }
                await session.execute(
                    update(ResumeSession)
                    .where(ResumeSession.id == address.id)
                    .values(state=new.value, **facts)
                )
            except IntegrityError:
                allowed = False
            await session.rollback()
        assert allowed is may_change(way[-1], new, was_opened=was_opened), (way, new)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "refused_by"),
    [
        ({"expires_at": EXPIRES + timedelta(hours=1)}, "keeps its purchase"),
        ({"token_sha256": "0" * 64}, "keeps its purchase"),
        ({"opened_at": OPENED + timedelta(minutes=1)}, "not rewritten"),
        ({"opened_at": None, "state": "ready"}, "not rewritten"),
        ({"state": "expired", "ended_at": EXPIRES - timedelta(seconds=1)}, "_end"),
        ({"state": "closed", "ended_at": REPORTED}, "_end"),
        ({"state": "closed", "ended_at": REPORTED, "close_reason": "expired"}, "_close_reason"),
        ({"state": "paid", "paid_at": REPORTED}, "_progress"),
    ],
)
async def test_what_happened_to_an_address_is_not_rewritten(
    kit: Kit, changes: dict[str, Any], refused_by: str
) -> None:
    address = await kit.opened()
    with pytest.raises(IntegrityError, match=refused_by):
        await kit.change(address.id, **changes)


@pytest.mark.asyncio
async def test_an_expired_address_ends_neither_the_purchase_nor_the_order(kit: Kit) -> None:
    async def facts() -> list[dict[str, Any]]:
        rows = []
        async with kit.shop.sessions() as session:
            for table, name, value in (
                ("purchases", "id", kit.purchase_id),
                ("recovery_cases", "id", kit.case_id),
                ("merchant_order_registrations", "provider_order_id", kit.shop.order_id),
            ):
                query = text(f"SELECT to_jsonb(t) FROM {table} t WHERE {name} = :value")  # noqa: S608
                rows.append((await session.execute(query, {"value": value})).scalar_one())
        return rows

    address = await kit.opened()
    before = await facts()
    await kit.change(address.id, state="expired", ended_at=ENDED)
    assert await facts() == before
    # The same order may get a new address, and the late payment still counts as this purchase.
    await kit.add(kit.address(recovery_action_id=await kit.another_action()))
    await kit.shop.webhook("b", "captured", 1510)
    assert (await kit.shop.purchase()).status == "paid"


# Credits


@pytest.mark.asyncio
async def test_two_workers_store_one_credit(kit: Kit) -> None:
    address = await kit.opened()
    await kit.shop.webhook("b", "captured", 1455)

    done = await asyncio.gather(
        *(kit.add(kit.credit(address)) for _ in range(3)), return_exceptions=True
    )
    assert [type(item) for item in done if item is not None] == [IntegrityError, IntegrityError]
    assert await kit.count(RecoveryCredit) == 1


@pytest.mark.asyncio
async def test_a_second_payment_or_address_adds_no_second_credit(kit: Kit) -> None:
    address = await kit.opened(state="closed", ended_at=REPORTED, close_reason="needs_person")
    later = kit.address(recovery_action_id=await kit.another_action())
    await kit.add(later)
    await kit.change(later.id, state="opened", opened_at=OPENED)
    await kit.shop.webhook("b", "captured", 1455)
    await kit.shop.webhook("c", "captured", 1456)
    await kit.add(kit.credit(address))

    for credit in (kit.credit(later, "c"), kit.credit(later)):
        with pytest.raises(IntegrityError, match="uq_recovery_credits"):
            await kit.add(credit)
    assert await kit.count(RecoveryCredit) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "refused_by"),
    [
        # The browser never reported this payment.
        ({"basis": "reported_by_address"}, "No captured payment"),
        ({"basis": "paid_on_link"}, "_route"),
        ({"basis": "extra_revenue"}, "_route"),
        # The action was no link.
        (
            {"route": "payment_link", "basis": "paid_on_link", "payment_link_id": "plink_1"},
            "No captured payment",
        ),
        ({"amount_minor": AMOUNT - 1}, "No captured payment"),
        ({"currency": "USD"}, "No captured payment"),
        ({"resume_session_id": None}, "No captured payment"),
    ],
)
async def test_a_credit_needs_its_payment_route_and_basis(
    kit: Kit, changes: dict[str, Any], refused_by: str
) -> None:
    address = await kit.opened()
    await kit.shop.webhook("b", "captured", 1455)
    with pytest.raises(IntegrityError, match=refused_by):
        await kit.add(kit.credit(address, **changes))
    await kit.add(kit.credit(address))


@pytest.mark.asyncio
async def test_only_money_that_razorpay_took_after_an_opening_is_credited(kit: Kit) -> None:
    address = kit.address()
    await kit.add(address)
    with pytest.raises(IntegrityError, match="No captured payment"):
        await kit.add(kit.credit(address, "a"))  # Known, but failed.
    with pytest.raises(IntegrityError, match="No captured payment"):
        await kit.add(kit.credit(address, "b"))  # Never heard of.
    await kit.shop.webhook("b", "captured", 1455)
    with pytest.raises(IntegrityError, match="No captured payment"):
        await kit.add(kit.credit(address))  # The address was never opened.
    await kit.change(address.id, state="closed", ended_at=REPORTED, close_reason="purchase_paid")


@pytest.mark.asyncio
async def test_a_reported_and_confirmed_payment_is_credited_as_such(kit: Kit) -> None:
    payment = kit.shop.payment_id("b")
    address = await kit.opened(
        state="payment_reported", payment_reported_at=REPORTED, reported_payment_id=payment
    )
    # A hint alone is no money.
    with pytest.raises(IntegrityError):
        await kit.add(kit.credit(address, basis="reported_by_address"))
    await kit.shop.webhook("b", "captured", 1455)
    before = await ledger(kit.shop)
    credit = kit.credit(address, basis="reported_by_address")
    await kit.add(credit)

    # T-28 stays open until M3-08: the row alone changes no number that anybody reads.
    assert await ledger(kit.shop) == before
    async with kit.shop.sessions.begin() as session:
        with pytest.raises(IntegrityError, match="not rewritten"):
            await session.execute(
                update(RecoveryCredit)
                .where(RecoveryCredit.id == credit.id)
                .values(basis="paid_while_address_open")
            )


def test_a_credit_has_no_place_for_a_claim_about_extra_money() -> None:
    names = " ".join(RecoveryCredit.__table__.columns.keys())
    assert not [word for word in ("extra", "incremental", "causal", "uplift") if word in names]


@pytest.mark.asyncio
async def test_a_credit_moves_only_with_a_joined_purchase(kit: Kit) -> None:
    address = await kit.opened()
    await kit.shop.webhook("b", "captured", 1455)
    credit = kit.credit(address)
    root = Purchase(
        provider="razorpay",
        account_id=kit.shop.account_id,
        reference_type="order",
        provider_reference=f"order_root_{kit.shop.order_id[-20:]}",
        amount_minor=AMOUNT,
        currency="INR",
        status="unpaid",
    )
    await kit.add(credit, root)

    async def move() -> None:
        async with kit.shop.sessions.begin() as session:
            await session.execute(
                update(RecoveryCredit)
                .where(RecoveryCredit.id == credit.id)
                .values(purchase_id=root.id)
            )

    with pytest.raises(IntegrityError, match="moves only"):
        await move()
    async with kit.shop.sessions.begin() as session:
        await session.execute(
            update(Purchase).where(Purchase.id == kit.purchase_id).values(joined_into_id=root.id)
        )
    async with kit.shop.sessions.begin() as session:
        await settle_purchase_join(session, purchase_id=kit.purchase_id, settled_at=at(1470))
    await move()


@pytest.mark.asyncio
async def test_the_ledger_can_name_the_original_order_only_without_a_link(kit: Kit) -> None:
    attempt = await kit.shop.attempt("a")

    def outcome(link: str | None) -> RecoveryOutcome:
        return RecoveryOutcome(
            recovery_case_id=kit.case_id,
            payment_attempt_id=attempt.id,
            recovery_action_id=kit.action_id,
            provider_payment_id=attempt.provider_payment_id,
            payment_link_id=link,
            status="recovered",
            attribution=RecoveryOutcomeAttribution.ORIGINAL_ORDER.value,
            original_amount_minor=AMOUNT,
            gross_recovered_minor=AMOUNT,
            currency="INR",
            outcome_fingerprint="a" * 64,
            occurred_at=at(1460),
        )

    with pytest.raises(IntegrityError, match="_financial_semantics"):
        await kit.add(outcome("plink_1"))
    await kit.add(outcome(None))


# Messages


async def claim(kit: Kit, now: datetime) -> tuple[UUID, UUID] | None:
    """How M3-10 will take a message: one worker each, also after a worker that never came back."""
    token = uuid4()
    async with kit.shop.sessions.begin() as session:
        row = (
            await session.execute(
                select(MerchantDelivery)
                .where(
                    MerchantDelivery.account_id == kit.shop.account_id,
                    (MerchantDelivery.next_attempt_at <= now)
                    | (MerchantDelivery.claim_expires_at <= now),
                )
                .with_for_update(skip_locked=True)
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        row.status, row.next_attempt_at = "sending", None
        row.claim_token, row.claim_expires_at = token, now + timedelta(minutes=1)
        row.attempt_count += 1
        row.last_attempt_at = now
        return row.id, token


async def confirm(kit: Kit, delivery_id: UUID, token: UUID, now: datetime) -> bool:
    async with kit.shop.sessions.begin() as session:
        done = await session.execute(
            update(MerchantDelivery)
            .where(MerchantDelivery.id == delivery_id, MerchantDelivery.claim_token == token)
            .values(status="confirmed", confirmed_at=now, claim_token=None, claim_expires_at=None)
            .returning(MerchantDelivery.id)
        )
        return done.scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_one_worker_holds_a_message_and_a_crash_gives_it_back(kit: Kit) -> None:
    address = kit.address()
    await kit.add(address, kit.delivery(address))

    first, second = await asyncio.gather(claim(kit, MADE), claim(kit, MADE))
    held = first or second
    assert held is not None and not (first and second)
    assert await claim(kit, MADE + timedelta(seconds=30)) is None

    # The worker is gone. The next one takes over, and the late answer of the first counts nothing.
    again = await claim(kit, MADE + timedelta(minutes=2))
    assert again is not None and again[0] == held[0]
    assert not await confirm(kit, *held, MADE + timedelta(minutes=3))
    assert await confirm(kit, *again, MADE + timedelta(minutes=3))
    async with kit.shop.sessions() as session:
        row = await session.get_one(MerchantDelivery, held[0])
        assert (row.status, row.attempt_count) == ("confirmed", 2)
    assert await claim(kit, MADE + timedelta(days=1)) is None


@pytest.mark.asyncio
async def test_a_repeat_sends_the_same_bytes_although_the_address_is_not_stored(kit: Kit) -> None:
    address = kit.address()
    intent = kit.intent(address)
    content, sha256 = stored_message(intent)
    await kit.add(
        address, kit.delivery(address, id=intent.event_id, message=content, body_sha256=sha256)
    )
    async with kit.shop.sessions() as session:
        row = await session.get_one(MerchantDelivery, intent.event_id)
    pay_url = f"https://pay.example/r/{address_token(KEY, address.id)}"
    assert body_again(row.message, row.body_sha256, pay_url=pay_url) == message_body(intent)
    # A changed key or page address must not send something else under the same event.
    for wrong in (None, pay_url.replace("pay.example", "other.example")):
        with pytest.raises(ValueError, match="not the one"):
            body_again(row.message, row.body_sha256, pay_url=wrong)


@pytest.mark.asyncio
async def test_a_stored_message_cannot_hold_an_address_or_contradict_itself(kit: Kit) -> None:
    address = kit.address()
    await kit.add(address)
    good = kit.delivery(address)
    whole = json.loads(message_body(kit.intent(address)))
    for message in (
        good.message | {"pay_url": whole["pay_url"]},
        good.message | {"note": whole["pay_url"]},
        good.message | {"sequence": 2},
        good.message | {"event_id": str(uuid4())},
        good.message | {"order_id": "order_of_somebody_else"},
        {"type": "recovery.intent"},
        {},
    ):
        with pytest.raises(IntegrityError):
            await kit.add(kit.delivery(address, id=good.id, message=message))
    await kit.add(good)


@pytest.mark.asyncio
async def test_messages_are_numbered_once_and_never_rewritten(kit: Kit) -> None:
    address = kit.address()
    first = kit.delivery(address)
    await kit.add(address, first)
    with pytest.raises(IntegrityError, match="_key"):  # The same step again.
        await kit.add(kit.delivery(address, 2))
    with pytest.raises(
        IntegrityError, match="_intent"
    ):  # One address, one intent, whatever the key says.
        await kit.add(kit.delivery(address, 2, idempotency_key=f"other:{uuid4()}"))

    async def change(**values: Any) -> None:
        async with kit.shop.sessions.begin() as session:
            await session.execute(
                update(MerchantDelivery).where(MerchantDelivery.id == first.id).values(**values)
            )

    sending = {
        "status": "sending",
        "next_attempt_at": None,
        "claim_token": uuid4(),
        "claim_expires_at": at(1500),
    }
    for values in (
        {"body_sha256": "0" * 64},
        {"status": "confirmed", "next_attempt_at": None, "confirmed_at": MADE},
        {"status": "needs_person", "next_attempt_at": None},
        sending,  # A try that is not counted.
    ):
        with pytest.raises(IntegrityError):
            await change(**values)
    await change(status="cancelled", next_attempt_at=None, problem="address_closed")
    with pytest.raises(IntegrityError, match="cannot go"):
        await change(status="waiting", next_attempt_at=MADE)


# Words


def test_the_database_knows_exactly_the_words_of_the_contract() -> None:
    def allowed(table: Any, name: str) -> str:
        return next(str(c.sqltext) for c in table.constraints if c.name == name)

    for table, name, words in (
        (ResumeSession, "ck_resume_sessions_state", AddressState),
        (ResumeSession, "ck_resume_sessions_close_reason", CloseReason),
        (RecoveryCredit, "ck_recovery_credits_route", [*Credit, *CreditRoute]),
        (MerchantDelivery, "ck_merchant_deliveries_kind", DeliveryKind),
        (MerchantDelivery, "ck_merchant_deliveries_status", DeliveryStatus),
    ):
        text_of_check = allowed(table.__table__, name)
        for word in words:
            assert f"'{word.value}'" in text_of_check
    assert CreditRoute.ORIGINAL_ORDER.value == RecoveryOutcomeAttribution.ORIGINAL_ORDER
