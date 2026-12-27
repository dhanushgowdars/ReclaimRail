"""The real rules of diagnosis, downtimes, control group and learning, on the real tables.

The small functions below show the smallest correct way from their types to the rows and back. They
are examples for the parts in the shadow, not these parts. Every payment here is made up.
"""

import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import astuple, replace
from datetime import datetime, timedelta
from itertools import permutations
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.intelligence import (
    ExperimentAssignment,
    FailureDiagnosis,
    ProviderDowntimeNotice,
    ProviderDowntimeRecord,
    PurchaseOutcome,
    StrategyChoice,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.webhook import WebhookEvent
from app.domain.experiments.assignment import Assignment, ControlSettings, Group, assign
from app.domain.experiments.estimate import Finding, estimate
from app.domain.experiments.outcomes import (
    AssignedPurchase,
    Capture,
    Outcome,
    OutcomeRule,
    PurchaseMoney,
    Result,
    Return,
    next_version,
    outcome_of,
)
from app.domain.incidents.downtime import (
    DowntimeSeverity,
    DowntimeStatus,
    Instrument,
    NoticeEffect,
    NoticeOrigin,
    ProviderDowntime,
    apply_notice,
)
from app.domain.payments.sequence import Answer
from app.domain.recovery import RecoveryPolicyOutcome
from app.domain.strategy.beliefs import Observation
from app.domain.strategy.options import NO_CONTACT, Hint, RecoveryOption, Route, Timing
from app.domain.strategy.selection import Choice
from app.domain.strategy.states import Authorization, LearningSettings, LearningState
from app.integrations.razorpay.downtimes import read_downtime_event
from app.integrations.razorpay.error_catalog import READ_ON
from app.integrations.razorpay.webhooks import RazorpayWebhookEnvelope
from app.services import shadow_parts
from app.services.payment_diagnosis_service import diagnose_purchase_payments
from app.services.payment_webhook_processor import process_canonical_payment_webhook
from app.services.recovery_options import permitted_options, policy_still_allows
from app.services.recovery_strategy_service import (
    StrategyDecision,
    StrategyRequest,
    StrategySettings,
    decide_strategy,
)
from app.services.shadow_parts import ShadowParts, run_shadow_jobs
from tests.test_purchase_recovery_integration import Shop, at, run_intake
from tests.test_purchase_recovery_integration import shop as shop

DRAW_KEY = "a key for draws that only this test uses"
ORIGIN = NoticeOrigin.PROVIDER_TEST_MODE


# --- From the types to the rows, and back. ------------------------------------------------------


def downtime_values(item: ProviderDowntime) -> dict[str, Any]:
    named = zip(item.instrument.__dataclass_fields__, astuple(item.instrument), strict=True)
    return {
        "method": item.method,
        "instrument": {name: value for name, value in named if value is not None},
        "unknown_fields": list(item.unknown_fields),
        "status": item.status.value,
        "severity": item.severity.value,
        "severities": [[moment.isoformat(), word.value] for moment, word in item.severities],
        "scheduled": item.scheduled,
        "begins_at": item.begins_at,
        "ends_at": item.ends_at,
        "updated_at": item.updated_at,
        "confirmed_at": item.confirmed_at,
        "gone_at": item.gone_at,
    }


def downtime_of(row: ProviderDowntimeRecord) -> ProviderDowntime:
    return ProviderDowntime(
        downtime_id=row.downtime_id,
        method=row.method,
        instrument=Instrument(**row.instrument),
        status=DowntimeStatus(row.status),
        severity=DowntimeSeverity(row.severity),
        scheduled=row.scheduled,
        begins_at=row.begins_at,
        ends_at=row.ends_at,
        updated_at=row.updated_at,
        confirmed_at=row.confirmed_at,
        origin=NoticeOrigin(row.origin),
        account_id=row.account_id,
        unknown_fields=tuple(row.unknown_fields),
        gone_at=row.gone_at,
        severities=tuple(
            (datetime.fromisoformat(moment), DowntimeSeverity(word))
            for moment, word in row.severities
        ),
    )


def assignment_of(row: ExperimentAssignment) -> Assignment:
    return Assignment(
        purchase_id=str(row.purchase_id),
        shop_id=row.account_id,
        generation=row.generation,
        group=Group(row.arm),
        control_ppm=row.control_ppm,
        draw=row.draw,
        assigned_at=row.assigned_at,
    )


def option_of(key: str) -> RecoveryOption:
    if key == NO_CONTACT.key:
        return NO_CONTACT
    route, hint, timing = key.split("/")
    return RecoveryOption(Route(route), Hint(hint), Timing(timing))


def choice_of(row: StrategyChoice) -> Choice:
    assert row.draw is not None and row.drawn is not None
    return Choice(
        purchase_id=str(row.purchase_id),
        state=LearningState(row.state),
        options=tuple(option_of(key) for key, _ in row.options),
        probabilities_ppm=tuple(chance for _, chance in row.options),
        draw=row.draw,
        drawn=option_of(row.drawn),
        chosen_at=row.chosen_at,
    )


def choice_row(
    decision: StrategyDecision,
    request: StrategyRequest,
    settings: StrategySettings,
    *,
    decision_id: UUID,
    now: datetime,
) -> StrategyChoice:
    record, choice = decision.as_record(), decision.choice
    same = (
        "version state why_fixed drawn drawn_ppm draw beliefs wins basis value_status eligible "
        "half ruling strategist_option failed"
    )
    return StrategyChoice(
        purchase_id=UUID(decision.purchase_id),
        recovery_decision_id=decision_id,
        account_id=request.assignment.shop_id,
        arm=decision.group.value,
        cause=request.cause,
        amount_minor=request.amount_minor,
        # In the order of the draw. `as_record` gives an object, and that would lose it.
        options=[list(item) for item in choice.by_key().items()] if choice else [],
        settings_used={
            "floor_ppm": settings.learning.floor_ppm,
            "costs": list(astuple(settings.costs)),
        },
        fixed_option=request.fixed.key if choice else None,
        chosen_at=now,
        **{name: record[name] for name in same.split()},
    )


# --- The smallest possible parts. ---------------------------------------------------------------


async def known_downtimes(session: AsyncSession, account_id: str) -> list[ProviderDowntime]:
    rows = await session.scalars(
        select(ProviderDowntimeRecord).where(ProviderDowntimeRecord.account_id == account_id)
    )
    return [downtime_of(row) for row in rows]


async def diagnose(session: AsyncSession, attempt_id: UUID, now: datetime) -> None:
    attempt = await session.get_one(PaymentAttempt, attempt_id)
    assert attempt.purchase_id is not None and attempt.account_id is not None
    found = await diagnose_purchase_payments(
        session,
        purchase_id=attempt.purchase_id,
        as_of=now,
        downtimes=await known_downtimes(session, attempt.account_id),
    )
    said = found.diagnosis
    facts = [
        {"evidence_id": fact.evidence_id, "field": fact.field, "value": fact.value}
        for fact in said.based_on
    ]
    digest = hashlib.sha256(
        json.dumps([facts, said.answer, said.reason, said.causes]).encode()
    ).hexdigest()
    newest = await session.scalar(
        select(FailureDiagnosis)
        .where(FailureDiagnosis.purchase_id == attempt.purchase_id)
        .order_by(FailureDiagnosis.number.desc())
        .limit(1)
    )
    if newest is not None and newest.facts_sha256 == digest:
        return
    session.add(
        FailureDiagnosis(
            purchase_id=attempt.purchase_id,
            number=newest.number + 1 if newest else 1,
            as_of=now,
            rules_version="example",
            table_version=READ_ON,
            facts_sha256=digest,
            answer=said.answer.value,
            reason=said.reason.value,
            causes=[cause.value for cause in said.causes],
            favoured_cause=said.favoured.value if said.favoured else None,
            about=said.about,
            cited_facts=facts,
            gaps=[gap.value for gap in said.gaps],
            records=dict(found.records),
            simulated=found.simulated,
            diagnosed_at=now,
        )
    )


async def hear(session: AsyncSession, event_id: UUID, now: datetime) -> None:
    event = await session.get_one(WebhookEvent, event_id)
    heard = read_downtime_event(
        RazorpayWebhookEnvelope.model_validate(event.payload), received_at=now, origin=ORIGIN
    )
    assert heard is not None and heard.account_id is not None
    row = await session.scalar(
        select(ProviderDowntimeRecord)
        .where(
            ProviderDowntimeRecord.account_id == heard.account_id,
            ProviderDowntimeRecord.origin == ORIGIN.value,
            ProviderDowntimeRecord.downtime_id == heard.downtime_id,
        )
        .with_for_update()
    )
    record, effect = apply_notice(downtime_of(row) if row else None, heard)
    if row is None:
        row = ProviderDowntimeRecord(
            provider="razorpay",
            account_id=heard.account_id,
            origin=ORIGIN.value,
            downtime_id=heard.downtime_id,
        )
        session.add(row)
    for name, value in downtime_values(record).items():
        setattr(row, name, value)
    await session.flush()
    session.add(
        ProviderDowntimeNotice(
            webhook_event_id=event_id,
            provider_downtime_id=row.id,
            effect=effect.value,
            handled_at=now,
        )
    )


@pytest_asyncio.fixture
async def joined(shop: Shop) -> AsyncIterator[Shop]:
    yield shop
    ours = select(ProviderDowntimeRecord.id).where(
        ProviderDowntimeRecord.account_id == shop.account_id
    )
    async with shop.sessions.begin() as session:
        await session.execute(
            delete(ProviderDowntimeNotice).where(
                ProviderDowntimeNotice.provider_downtime_id.in_(ours)
            )
        )
        await session.execute(
            delete(ProviderDowntimeRecord).where(
                ProviderDowntimeRecord.account_id == shop.account_id
            )
        )
        await session.execute(
            delete(PurchaseOutcome).where(
                PurchaseOutcome.purchase_id.in_(
                    select(ExperimentAssignment.purchase_id).where(
                        ExperimentAssignment.account_id == shop.account_id
                    )
                )
            )
        )
        for model in (StrategyChoice, ExperimentAssignment):
            await session.execute(delete(model).where(model.account_id == shop.account_id))


async def run_jobs(shop: Shop, *, days: float = 0) -> int:
    return await run_shadow_jobs(shop.sessions, now=at(0) + timedelta(days=4_000 + days))


async def downtime_event(shop: Shop, status: str, minute: int, **entity: Any) -> None:
    made = int(at(minute).timestamp())
    payload = {
        "entity": "event",
        "account_id": shop.account_id,
        "event": f"payment.downtime.{status}",
        "contains": ["payment.downtime"],
        "payload": {
            "payment.downtime": {
                "entity": {
                    "id": f"down_{shop.order_id.replace('_', '')}",
                    "entity": "payment.downtime",
                    "method": "upi",
                    "begin": int(at(-30).timestamp()),
                    "end": made if status == "resolved" else None,
                    "status": status,
                    "scheduled": False,
                    "severity": "medium",
                    "instrument": {},
                    "created_at": int(at(-30).timestamp()),
                    "updated_at": made,
                }
                | entity
            }
        },
        "created_at": made,
    }
    event = WebhookEvent(
        id=uuid4(),
        provider="razorpay",
        provider_event_id=f"evt_{uuid4().hex}",
        event_type=f"payment.downtime.{status}",
        account_id=shop.account_id,
        provider_created_at=at(minute),
        payload=payload,
        payload_sha256=uuid4().hex * 2,
        processing_status="received",
        delivery_count=1,
        first_received_at=at(minute),
        last_received_at=at(minute),
    )
    async with shop.sessions.begin() as session:
        session.add(event)
    async with shop.sessions.begin() as session:
        await process_canonical_payment_webhook(session, event.id, processed_at=at(minute))


async def diagnoses(shop: Shop) -> list[FailureDiagnosis]:
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(FailureDiagnosis)
                .where(FailureDiagnosis.purchase_id == purchase.id)
                .order_by(FailureDiagnosis.number)
            )
        )


# --- Diagnosis and downtimes. -------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "answer"),
    [
        ("incorrect_pin", Answer.KNOWN_CAUSE),
        ("payment_timed_out", Answer.HYPOTHESIS),
        ("payment_failed", Answer.CANNOT_BE_KNOWN),
        (None, Answer.EVIDENCE_MISSING),
    ],
)
async def test_every_kind_of_answer_of_the_rules_can_be_stored(
    joined: Shop, monkeypatch: pytest.MonkeyPatch, reason: str | None, answer: Answer
) -> None:
    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_failed_payment=diagnose))
    await joined.webhook("a", "failed", 0, extra={"error_reason": reason})
    assert await diagnoses(joined) == [], "never while the payment is stored"
    assert await run_jobs(joined) == 1
    (row,) = await diagnoses(joined)
    assert row.answer == answer.value
    assert row.records["attempt-1"] == joined.payment_id("a")
    assert (await joined.attempt("a")).current_state == "failed"


@pytest.mark.asyncio
async def test_an_announced_outage_reaches_the_diagnosis_of_the_payment(
    joined: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        shadow_parts, "PARTS", ShadowParts(after_failed_payment=diagnose, after_downtime_event=hear)
    )
    # Razorpay's word counts for 15 minutes after it was given.
    await downtime_event(joined, "started", -10, severity="high")
    assert await run_jobs(joined) == 1
    await joined.webhook("a", "failed", 0, extra={"error_reason": "payment_failed"})
    assert await run_jobs(joined) == 1
    (row,) = await diagnoses(joined)
    assert row.answer == Answer.HYPOTHESIS.value, "an outage is never proof of a cause"
    assert (row.reason, row.causes) == ("outage_at_that_time", ["bank_or_app_down"])
    assert any("downtime" in name for name in row.records)


@pytest.mark.asyncio
@pytest.mark.parametrize("order", list(permutations(("started", "updated", "resolved"))))
async def test_notices_in_any_order_lead_to_the_same_record(
    joined: Shop, monkeypatch: pytest.MonkeyPatch, order: tuple[str, ...]
) -> None:
    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_downtime_event=hear))
    minutes = {"started": 0, "updated": 5, "resolved": 10}
    for status in order:
        await downtime_event(
            joined, status, minutes[status], severity="high" if status == "updated" else "medium"
        )
        assert await run_jobs(joined) == 1
    async with joined.sessions() as session:
        (known,) = await known_downtimes(session, joined.account_id)
        effects = list(
            await session.scalars(
                select(ProviderDowntimeNotice.effect)
                .join(ProviderDowntimeRecord)
                .where(ProviderDowntimeRecord.account_id == joined.account_id)
            )
        )
    assert (known.status, known.ends_at) == (DowntimeStatus.RESOLVED, at(10).replace(microsecond=0))
    assert [word.value for _, word in known.severities] == ["medium", "high", "medium"]
    assert effects.count(NoticeEffect.NEW.value) == 1 and len(effects) == 3


# --- Control group, choice and outcome. ---------------------------------------------------------


def shop_settings(account_id: str, state: LearningState) -> StrategySettings:
    given = Authorization(account_id, state, "owner", at(-60))
    allowed = None if state is LearningState.FIXED else given
    return StrategySettings(LearningSettings(account_id, state, allowed))


def learned_from(options: tuple[RecoveryOption, ...]) -> list[Observation]:
    """Made-up finished purchases: today's step brought more payments than no contact."""
    chances = {option.key: 1_000_000 // len(options) for option in options}
    return [
        Observation(
            purchase_id=f"earlier-{number}",
            cause="wrong_details",
            band="under_500",
            probabilities_ppm=chances,
            drawn=options[number % len(options)].key,
            success=number % len(options) == 0 or number % 9 == 0,
        )
        for number in range(600)
    ]


def learner(
    state: LearningState, control_ppm: int, seen: list[StrategyDecision]
) -> shadow_parts.Part:
    async def learn(session: AsyncSession, decision_id: UUID, now: datetime) -> None:
        found = await permitted_options(
            session, decision_id=decision_id, now=now, original_order=None
        )
        assert found is not None and found.allowed, found
        purchase = str(found.purchase_id)
        if await session.scalar(
            select(StrategyChoice.id).where(StrategyChoice.purchase_id == found.purchase_id)
        ):
            return
        group = assign(
            ControlSettings(found.account_id, control_ppm, 2),
            purchase_id=purchase,
            secret=DRAW_KEY,
            now=now,
        )
        session.add(
            ExperimentAssignment(
                purchase_id=found.purchase_id,
                account_id=group.shop_id,
                generation=group.generation,
                arm=group.group.value,
                control_ppm=group.control_ppm,
                draw=group.draw,
                price_minor=found.amount_minor,
                currency=found.currency,
                assigned_at=now,
            )
        )
        await session.flush()
        request = StrategyRequest(
            assignment=group,
            amount_minor=found.amount_minor,
            cause="wrong_details",
            cause_is_certain=True,
            fixed=found.fixed,
            allowed=found.allowed,
        )
        settings = shop_settings(found.account_id, state)
        decision = await decide_strategy(
            request,
            settings,
            observations=learned_from(found.allowed),
            finished_outcomes=1_000,
            secret=DRAW_KEY,
            now=now,
        )
        seen.append(decision)
        row = choice_row(decision, request, settings, decision_id=decision_id, now=now)
        if decision.choice is not None:
            row.policy_answer = (
                "allow"
                if await policy_still_allows(
                    session,
                    decision.choice.drawn,
                    decision_id=decision_id,
                    now=now,
                    original_order=None,
                )
                else "refused"
            )
        session.add(row)

    return learn


async def purchase_with_a_decision(shop: Shop) -> UUID:
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await run_intake(shop, 30)
    return (await shop.purchase()).id


@pytest.mark.asyncio
@pytest.mark.parametrize("state", list(LearningState))
async def test_a_choice_comes_back_from_its_row_exactly_as_it_was_made(
    joined: Shop, monkeypatch: pytest.MonkeyPatch, state: LearningState
) -> None:
    seen: list[StrategyDecision] = []
    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_decision=learner(state, 0, seen)))
    purchase_id = await purchase_with_a_decision(joined)
    assert await run_jobs(joined) >= 1
    async with joined.sessions() as session:
        row = (
            await session.scalars(
                select(StrategyChoice).where(StrategyChoice.purchase_id == purchase_id)
            )
        ).one()
        decision = await session.get_one(RecoveryDecisionRecord, row.recovery_decision_id)
    assert seen[0].failed is None and row.state == state.value
    assert choice_of(row) == seen[0].choice, "the option still follows from the draw"
    assert (row.policy_answer, row.in_force) == ("allow", False)
    # What the product decided is what it would have decided without the part.
    assert decision.purchase_id == purchase_id
    assert row.fixed_option == "payment_link/none/first_allowed"


@pytest.mark.asyncio
async def test_a_customer_left_alone_gets_no_choice_and_still_an_outcome(
    joined: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[StrategyDecision] = []
    # The draw is fixed by the secret and the names. The largest share is one half.
    monkeypatch.setattr("app.domain.experiments.assignment.draw_below", lambda *_, **__: 7)
    monkeypatch.setattr(
        shadow_parts,
        "PARTS",
        ShadowParts(after_decision=learner(LearningState.EXPLORING, 500_000, seen)),
    )
    purchase_id = await purchase_with_a_decision(joined)
    assert await run_jobs(joined) >= 1
    async with joined.sessions() as session:
        choice = (
            await session.scalars(
                select(StrategyChoice).where(StrategyChoice.purchase_id == purchase_id)
            )
        ).one()
        row = (
            await session.scalars(
                select(ExperimentAssignment).where(ExperimentAssignment.purchase_id == purchase_id)
            )
        ).one()
    assert (choice.arm, choice.options, choice.drawn) == ("control", [], None)

    group, rule = assignment_of(row), OutcomeRule()
    due = rule.ready_at(group)
    name = group.purchase_id
    paid = Capture("pay_1", row.price_minor, group.assigned_at + timedelta(days=1))
    money = PurchaseMoney(name, row.price_minor, row.currency, (paid,))
    first = outcome_of(group, money, read_at=due)
    assert first is not None and outcome_of(group, money, read_at=due - timedelta(1)) is None
    back = Return("rfnd_1", "pay_1", row.price_minor, due + timedelta(days=2))
    later = outcome_of(group, replace(money, returns=(back,)), read_at=due + timedelta(days=3))
    assert later is not None
    second = next_version(first, later)
    async with joined.sessions.begin() as session:
        for item in (first, second):
            session.add(
                PurchaseOutcome(
                    purchase_id=purchase_id,
                    version=item.version,
                    result=item.result.value,
                    kept_minor=item.kept_minor,
                    price_minor=item.price_minor,
                    currency=item.currency,
                    due_at=due,
                    read_at=item.read_at,
                )
            )
            await session.flush()
    async with joined.sessions() as session:
        rows = (
            await session.scalars(
                select(PurchaseOutcome)
                .where(PurchaseOutcome.purchase_id == purchase_id)
                .order_by(PurchaseOutcome.version)
            )
        ).all()
    back_again = [
        Outcome(
            purchase_id=str(item.purchase_id),
            result=Result(item.result),
            kept_minor=item.kept_minor,
            price_minor=item.price_minor,
            currency=item.currency,
            read_at=item.read_at,
            version=item.version,
        )
        for item in rows
    ]
    assert back_again == [first, second]
    assert [item.result for item in back_again] == [Result.PAID, Result.RETURNED]
    counted = estimate([AssignedPurchase(group, row.price_minor, row.currency, back_again[-1])])
    assert counted.finding is Finding.NOT_ENOUGH, "one purchase says nothing about an effect"


# --- What the policy lets the learner see. ------------------------------------------------------


@pytest.mark.asyncio
async def test_the_list_follows_the_policy_and_never_the_learner(joined: Shop) -> None:
    async def ask(minute: float) -> Any:
        purchase = await joined.purchase()
        async with joined.sessions() as session:
            decision = (
                await session.scalars(
                    select(RecoveryDecisionRecord)
                    .where(RecoveryDecisionRecord.purchase_id == purchase.id)
                    .order_by(RecoveryDecisionRecord.decided_at.desc())
                )
            ).first()
            assert decision is not None
            found = await permitted_options(
                session, decision_id=decision.id, now=at(minute), original_order=None
            )
            assert found is not None
            again = await policy_still_allows(
                session, found.fixed, decision_id=decision.id, now=at(minute), original_order=None
            )
            silent = await policy_still_allows(
                session, NO_CONTACT, decision_id=decision.id, now=at(minute), original_order=None
            )
            return found, again, silent

    await purchase_with_a_decision(joined)
    two_days = 60 * 48
    found, again, silent = await ask(two_days)
    assert found.policy_answer == RecoveryPolicyOutcome.ALLOW.value, found
    assert found.allowed == (found.fixed, NO_CONTACT) and again and silent
    # The permission to contact the customer is taken back. The policy alone would not notice.
    attempt = await joined.attempt("a")

    async def permission(given: bool) -> None:
        async with joined.sessions.begin() as session:
            await session.execute(
                update(RecoveryCase)
                .where(RecoveryCase.payment_attempt_id == attempt.id)
                .values(customer_contact_allowed=given)
            )

    await permission(False)
    found, again, silent = await ask(two_days)
    assert (found.allowed, again, silent) == ((), False, True)
    assert found.product_would == "pause_recovery"
    await permission(True)
    # The customer has paid another way: nothing is allowed any more, whatever was chosen before.
    await joined.webhook("b", "captured", two_days + 1)
    found, again, silent = await ask(two_days + 2)
    assert found.allowed == () and found.guardrails and not again and silent
