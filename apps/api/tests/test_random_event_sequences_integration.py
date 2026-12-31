"""Random mixes of events, retries, crashes and time, checked after every step.

Each seed is a different story about one shop purchase with two Razorpay orders. The
seed is in the test name, so a failing story can be replayed exactly.
"""

import asyncio
import random
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryApproval, RecoveryCase
from app.db.models.recovery_outcome import RecoveryOutcome
from app.db.models.recovery_stop import RecoveryStop
from app.integrations.razorpay.payment_links import RazorpayPaymentLinkProviderError
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_action_executor import (
    RecoveryActionInProgressError,
    RecoveryActionNotDueError,
    RecoveryActionNotExecutableError,
    RecoveryActionProviderFailure,
    UnconfirmedLinkDecision,
    decide_unconfirmed_payment_link,
    payment_link_reference,
    prepare_recovery_payment_link_action,
)
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    RecoveryApprovalStateError,
    decide_recovery_approval,
)
from app.services.recovery_compensation_batch import run_recovery_compensation_batch
from app.services.recovery_dashboard_service import LedgerEntryType, list_ledger_purchases
from app.services.recovery_invariant_monitor import find_invariant_violations
from app.services.recovery_outcome_batch import run_recovery_outcome_batch
from app.services.recovery_plan_service import RecoveryCaseNotPlannableError
from app.services.recovery_stop_service import (
    RecoveryStopConflictError,
    activate_recovery_stop,
    release_recovery_stop,
)
from tests.money_check import no_difference
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_safe_core_integration import UNCERTAIN, learn_shop_number, second_order, shop_number

__all__ = ["shop"]

# The last three once broke a rule. They stay so that it cannot come back.
SEEDS = (*range(24), 1053, 2024, 2031)
STEPS = 45
# Two workers meeting on the same rows is allowed to end in one of these.
EXPECTED_REFUSALS = (
    RecoveryActionNotExecutableError,
    RecoveryActionNotDueError,
    RecoveryActionProviderFailure,
    RecoveryApprovalConflictError,
    RecoveryApprovalStateError,
    RecoveryCaseNotPlannableError,
    RecoveryStopConflictError,
)


@dataclass
class Story:
    shop: Shop
    rng: random.Random
    number_known: bool
    minute: float = 0
    names: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)

    def order_of(self, name: str) -> str | None:
        return second_order(self.shop) if name.startswith("s") else None

    def new_name(self, order: str | None = None) -> str:
        name = f"{order or self.rng.choice('fs')}{len(self.names)}"
        self.names.append(name)
        return name

    async def payment(self, status: str, name: str | None = None) -> None:
        extra: dict[str, object] = shop_number(self.shop) if self.number_known else {}
        if status == "failed" and self.rng.random() < 0.05:
            extra |= UNCERTAIN
        name = name or self.new_name()
        # Events may arrive late, so they can carry an older time.
        when = max(0.0, self.minute - self.rng.choice([0, 0, 1, 5]))
        await self.shop.webhook(name, status, when, order_id=self.order_of(name), extra=extra)

    async def fails(self) -> None:
        await self.payment("failed")

    async def succeeds(self) -> None:
        if self.rng.random() < 0.15:
            await self.payment(self.rng.choice(["captured", "authorized"]))

    async def succeeds_late(self) -> None:
        if self.names and self.rng.random() < 0.15:
            await self.payment("captured", self.rng.choice(self.names))

    async def is_repeated(self) -> None:
        if self.names:
            await self.payment("failed", self.rng.choice(self.names))

    async def opens_cases(self) -> None:
        stored = {payment.provider_payment_id for payment in await self.rows(PaymentAttempt)}
        names = [name for name in self.names if self.shop.payment_id(name) in stored]
        for name in self.rng.sample(names, min(2, len(names))):
            await self.shop.open_case(name, self.minute)

    async def plans(self) -> None:
        for case in await self.rows(RecoveryCase):
            due = case.next_action_at is not None and case.next_action_at <= at(self.minute)
            if case.status == "open" or (case.status == "waiting" and due):
                threshold = self.rng.choice([1, 1_000_000])
                await self.shop.replan(case.id, self.minute, approval_threshold_minor=threshold)

    async def approves(self) -> None:
        for approval in await self.rows(RecoveryApproval):
            if approval.status == "pending":
                async with self.shop.sessions.begin() as session:
                    await decide_recovery_approval(
                        session,
                        approval_id=approval.id,
                        decision=RecoveryApprovalDecision.APPROVE,
                        reviewer_id="reviewer",
                        reason="Random story",
                        expected_version=approval.version,
                        decided_at=at(self.minute),
                    )

    async def link_worker(self) -> None:
        await run_recovery_action_batch(
            self.shop.sessions,
            provider=self.shop.links.provider,
            reference_time=at(self.minute),
        )

    async def link_worker_crashes(self) -> None:
        for action in await self.rows(RecoveryAction):
            if action.action_type == "create_payment_link" and action.status == "allowed":
                try:
                    async with self.shop.sessions.begin() as session:
                        preparation = await prepare_recovery_payment_link_action(
                            session, action_id=action.id, executed_at=at(self.minute)
                        )
                except RecoveryActionInProgressError:
                    continue  # Another worker took this action first.
                if preparation.prepared is not None and self.rng.random() < 0.5:
                    with suppress(RazorpayPaymentLinkProviderError):
                        await self.shop.links.create_payment_link(preparation.prepared.request)

    async def loses_the_next_answer(self) -> None:
        field_name = self.rng.choice(["lose_next_create_answer", "lose_next_create_request"])
        setattr(self.shop.links, field_name, True)

    async def search_breaks_or_heals(self) -> None:
        self.shop.links.search_fails = self.rng.random() < 0.3
        self.shop.links.search_is_blind = self.rng.random() < 0.3

    async def person_checks_the_link(self) -> None:
        for action in await self.rows(RecoveryAction):
            if action.status == "needs_check":
                async with self.shop.sessions.begin() as session:
                    await decide_unconfirmed_payment_link(
                        session,
                        action_id=action.id,
                        decision=self.rng.choice(list(UnconfirmedLinkDecision)),
                        operator_id="operator",
                        reason="Random story",
                        decided_at=at(self.minute),
                    )

    async def guard(self) -> None:
        await run_recovery_compensation_batch(
            self.shop.sessions,
            provider=self.shop.links.provider,
            reference_time=at(self.minute),
        )

    async def outcomes(self) -> None:
        await run_recovery_outcome_batch(
            self.shop.sessions,
            provider=self.shop.links.provider,
            reference_time=at(self.minute),
        )

    async def customer_pays_the_link(self) -> None:
        payable = [link for link in self.shop.links.links.values() if link["status"] == "created"]
        if payable and self.rng.random() < 0.4:
            link = self.rng.choice(payable)
            name = f"link{link['id'][-6:]}"
            link |= {
                "status": "paid",
                "amount_paid": AMOUNT,
                "payments": [{"payment_id": self.shop.payment_id(name), "status": "captured"}],
            }
            if self.rng.random() < 0.7:
                await self.shop.webhook(
                    name,
                    "captured",
                    self.minute,
                    order_id=f"order_{name}_{self.shop.order_id[-20:]}",
                )

    async def refunds(self) -> None:
        paid = [p for p in await self.rows(PaymentAttempt) if p.current_state == "captured"]
        if paid and self.rng.random() < 0.3:
            name = self.rng.choice(paid).provider_payment_id.split("_")[1]
            order = f"order_{name}_{self.shop.order_id[-20:]}" if name.startswith("link") else None
            await self.shop.webhook(
                name, "refunded", self.minute, order_id=order or self.order_of(name)
            )

    async def shop_number_is_learned(self) -> None:
        stored = {payment.provider_payment_id for payment in await self.rows(PaymentAttempt)}
        for name in [name for name in self.names if self.shop.payment_id(name) in stored]:
            await learn_shop_number(self.shop, name, self.minute)

    async def stop_switch(self) -> None:
        active = [stop for stop in await self.rows(RecoveryStop) if stop.released_at is None]
        async with self.shop.sessions.begin() as session:
            if active:
                await release_recovery_stop(
                    session,
                    stop_id=active[0].id,
                    reason="Random story",
                    released_by="operator",
                    released_at=at(self.minute),
                )
            else:
                await activate_recovery_stop(
                    session,
                    account_id=self.shop.account_id,
                    reason="Random story",
                    activated_by="operator",
                    activated_at=at(self.minute),
                )

    async def rows(self, model: Any) -> list[Any]:
        async with self.shop.sessions() as session:
            mine = select(PaymentAttempt.id).where(
                PaymentAttempt.provider_payment_id.like(f"pay_%_{self.shop.order_id[-20:]}")
            )
            cases = select(RecoveryCase.id).where(RecoveryCase.payment_attempt_id.in_(mine))
            where = {
                PaymentAttempt: PaymentAttempt.id.in_(mine),
                RecoveryCase: RecoveryCase.payment_attempt_id.in_(mine),
                RecoveryAction: RecoveryAction.recovery_case_id.in_(cases),
                RecoveryApproval: RecoveryApproval.recovery_case_id.in_(cases),
                RecoveryOutcome: RecoveryOutcome.recovery_case_id.in_(cases),
                RecoveryStop: RecoveryStop.account_id == self.shop.account_id,
                Purchase: Purchase.provider_reference.contains(self.shop.order_id[-20:]),
            }[model]
            return list(await session.scalars(select(model).where(where).order_by(model.id)))

    async def run(self, event: Callable[[], Awaitable[None]]) -> None:
        try:
            await event()
        except EXPECTED_REFUSALS as error:
            self.log.append(f"  refused: {type(error).__name__}")
        except DBAPIError as error:
            # PostgreSQL ends one side of a deadlock. Workers retry it.
            if "deadlock" not in str(error).casefold():
                raise
            self.log.append("  deadlock, retried")
            await self.run(event)

    async def check(self) -> None:
        purchases = {purchase.id: purchase for purchase in await self.rows(Purchase)}
        cases = await self.rows(RecoveryCase)
        actions = await self.rows(RecoveryAction)

        slots = [
            case.purchase_id
            for case in cases
            if case.status not in {"recovered", "exhausted", "cancelled"}
            and case.link_withdrawal_reason is None
        ]
        assert len(slots) == len(set(slots)), "two recoveries hold one purchase"

        async with self.shop.sessions() as session:
            violations = [
                item
                for item in await find_invariant_violations(session, checked_at=at(self.minute))
                if item.account_id in {self.shop.account_id, None}
            ]
            assert violations == []
            claimed = {
                row.purchase_id: row.amount_minor
                for row in await list_ledger_purchases(
                    session, currency="INR", entry=LedgerEntryType.RECOVERED, limit=1000
                )
                if row.purchase_id in purchases
            }

        # Every rupee claimed belongs to a link Razorpay reports as paid.
        paid_links = {
            link["id"] for link in self.shop.links.links.values() if link["status"] == "paid"
        }
        by_case = {
            action.recovery_case_id: action.provider_action_id
            for action in actions
            if action.provider_action_id is not None
        }
        for purchase_id, amount in claimed.items():
            assert 0 < amount <= AMOUNT
            case_id = purchases[purchase_id].paid_recovery_case_id
            assert by_case.get(case_id) in paid_links or case_id in await self.paid_another_way()

        # One action never makes two links, whatever was lost or retried.
        references = [link["reference_id"] for link in self.shop.links.links.values()]
        assert len(references) == len(set(references))

    async def paid_another_way(self) -> set[UUID | None]:
        """Cases whose money came without a link. These stories have none."""
        return set()

    async def check_nothing_payable_is_left(self) -> None:
        """After the workers catch up, no paid purchase has a link that can be paid."""
        purchases = {purchase.id: purchase for purchase in await self.rows(Purchase)}
        cases = {case.id: case for case in await self.rows(RecoveryCase)}
        payable = {
            link["reference_id"]
            for link in self.shop.links.links.values()
            if link["status"] == "created"
        }
        owners = {
            payment_link_reference(action): purchases[cases[action.recovery_case_id].purchase_id]
            for action in await self.rows(RecoveryAction)
            if payment_link_reference(action) in payable
        }
        assert owners.keys() == payable, "a payable link belongs to no action"
        assert all(purchase.status == "unpaid" for purchase in owners.values())
        assert len({purchase.id for purchase in owners.values()}) == len(owners)


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", SEEDS)
async def test_no_story_breaks_a_payment_rule(shop: Shop, seed: int) -> None:
    rng = random.Random(seed)
    story = Story(shop, rng, number_known=rng.random() < 0.6)
    events: dict[Callable[[], Awaitable[None]], int] = {
        story.fails: 3,
        story.succeeds: 1,
        story.succeeds_late: 1,
        story.is_repeated: 1,
        story.opens_cases: 5,
        story.plans: 5,
        story.approves: 3,
        story.link_worker: 5,
        story.link_worker_crashes: 1,
        story.loses_the_next_answer: 1,
        story.search_breaks_or_heals: 1,
        story.person_checks_the_link: 1,
        story.guard: 3,
        story.outcomes: 2,
        story.customer_pays_the_link: 2,
        story.refunds: 1,
        story.shop_number_is_learned: 1,
        story.stop_switch: 1,
    }
    try:
        # Start where the risk is: a failure, often on both orders, and a planned link.
        for order in rng.choice(["f", "s", "fs", "fs"]):
            await story.payment("failed", story.new_name(order))
        story.minute = 1
        for event in (story.opens_cases, story.plans, story.approves):
            await story.run(event)
        if rng.random() < 0.5:
            await story.loses_the_next_answer()

        for _ in range(STEPS):
            story.minute += rng.choice([0, 0.1, 0.6, 2, 5, 12])
            together = rng.choices(list(events), list(events.values()), k=rng.choice([1, 1, 2]))
            story.log.append(
                f"{story.minute:.1f} min: " + " + ".join(event.__name__ for event in together)
            )
            results = await asyncio.gather(
                *(story.run(event) for event in together), return_exceptions=True
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result
            await story.check()

        shop.links.lose_next_create_answer = shop.links.lose_next_create_request = False
        shop.links.search_fails = shop.links.search_is_blind = False
        if story.number_known or rng.random() < 0.5:
            await story.shop_number_is_learned()
        for _ in range(12):
            story.minute += timedelta(minutes=30).total_seconds() / 60
            for event in (story.guard, story.link_worker, story.outcomes):
                await story.run(event)
        await story.check()
        await story.check_nothing_payable_is_left()
        # The workers have caught up. Now the raw events alone must lead to the same money.
        await no_difference(shop, story.minute)
    except Exception:
        print("\n".join(story.log))
        raise


@pytest.mark.asyncio
async def test_the_checks_above_can_fail(shop: Shop) -> None:
    """A story checker that accepts anything would prove nothing."""
    story = Story(shop, random.Random(0), number_known=True)
    case_id, action_id = await shop.case_with_link()
    await story.check()
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == shop.order_id)
            .values(
                status="paid",
                paid_at=at(4),
                paid_source="customer_payment",
                paid_provider_payment_id="pay_x",
            )
        )
    with pytest.raises(AssertionError):
        await story.check_nothing_payable_is_left()
