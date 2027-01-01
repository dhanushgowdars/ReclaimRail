"""Control group, outcomes, choice and learning on the real tables: C2 of M9 and M5.

The real services run against PostgreSQL; Razorpay is the in-memory stand-in. The two parts are
entered in `PARTS` exactly as session A is asked to enter them. All of it is in the shadow: what
the product does to a customer is the same with and without them.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import delete, func, literal, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models.intelligence import (
    ExperimentAssignment,
    FailureDiagnosis,
    LearningSetting,
    OptionBelief,
    PurchaseOutcome,
    ShadowJob,
    StrategyChoice,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.webhook import WebhookEvent
from app.domain.experiments.assignment import ControlSettings, assign
from app.domain.experiments.draws import ONE
from app.domain.experiments.estimate import Finding
from app.domain.recovery.contact_hours import ContactHoursPolicy
from app.domain.strategy.beliefs import Observation
from app.domain.strategy.options import NO_CONTACT, Hint, RecoveryOption, Route, Timing
from app.domain.strategy.strategist import Packet
from app.services import payment_intelligence, shadow_diagnosis, shadow_parts
from app.services import purchase_outcome_reader as reader
from app.services import shadow_learning as learning
from app.services.commercial_measurement_service import measure_shop
from app.services.payment_intelligence import DiagnosisSweep
from app.services.shadow_learning import Taught, learning_every_hour, record_choice
from app.services.shadow_parts import ShadowParts, run_shadow_jobs
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, run_intake
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_shadow_parts_integration import diagnosis

KEY = "a key for draws that only these tests use"
LINK = RecoveryOption(Route.PAYMENT_LINK)
DETAILS = RecoveryOption(Route.PAYMENT_LINK, Hint.CORRECT_DETAILS)
LATER = RecoveryOption(Route.PAYMENT_LINK, timing=Timing.NEXT_WINDOW)
DAY = 24 * 60.0
DECIDED = 30.0


@pytest_asyncio.fixture(autouse=True)
async def parts(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setattr(
        shadow_parts,
        "PARTS",
        ShadowParts(
            after_decision=learning.after_decision, learning_every_hour=learning.learning_every_hour
        ),
    )
    use_key(monkeypatch, KEY)
    yield
    async with shop.sessions.begin() as session:
        for model in (LearningSetting, OptionBelief):
            await session.execute(delete(model).where(model.account_id == shop.account_id))
        await session.execute(delete(ShadowJob).where(ShadowJob.part == "learning_every_hour"))


def use_key(monkeypatch: pytest.MonkeyPatch, key: str | None) -> None:
    found = SimpleNamespace(
        learning_draw_key=SecretStr(key) if key else None,
        original_order_recovery_enabled=False,
        contact_hours=ContactHoursPolicy(),
    )
    monkeypatch.setattr(learning, "get_settings", lambda: found)


async def rows(shop: Shop, model: Any) -> list[Any]:
    """Of this shop's purchases, the oldest version first."""
    async with shop.sessions() as session:
        found = await session.scalars(
            select(model)
            .join(Purchase, Purchase.id == model.purchase_id)
            .where(Purchase.provider_reference.contains(shop.order_id[-20:]))
        )
        return sorted(found, key=lambda row: getattr(row, "version", 0) or 0)


async def set_up(shop: Shop, **changes: Any) -> None:
    async with shop.sessions.begin() as session:
        session.add(
            LearningSetting(
                **{
                    "account_id": shop.account_id,
                    "version": 1,
                    "generation": 1,
                    "changed_by": "owner",
                    "changed_at": at(-1),
                }
                | changes
            )
        )


async def decided(shop: Shop, *, reported: bool = False) -> UUID:
    """A failed payment that today's rules want to recover with a link."""
    if not reported:
        await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await run_intake(shop, DECIDED)
    async with shop.sessions() as session:
        found = await session.scalar(
            select(RecoveryDecisionRecord.id).where(
                RecoveryDecisionRecord.purchase_id == (await shop.purchase()).id,
                RecoveryDecisionRecord.intervention == "suggest_recovery_link",
            )
        )
    assert found is not None
    return found


async def jobs(shop: Shop, minute: float = 31) -> int:
    return await run_shadow_jobs(shop.sessions, now=at(minute))


async def assigned(shop: Shop) -> ExperimentAssignment:
    await decided(shop)
    await jobs(shop)
    (row,) = await rows(shop, ExperimentAssignment)
    return row


async def hour(shop: Shop, day: float) -> None:
    async with shop.sessions.begin() as session:
        await learning_every_hour(session, uuid4(), at(DECIDED + day * DAY))


async def results(shop: Shop) -> list[tuple[int, str, int]]:
    return [(row.version, row.result, row.kept_minor) for row in await rows(shop, PurchaseOutcome)]


# --- The draw and the choice. -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_decision_is_drawn_once_with_values_that_can_be_repeated(shop: Shop) -> None:
    decision_id = await decided(shop)
    assert await rows(shop, ExperimentAssignment) == [], "nothing runs inside the decision"
    await asyncio.gather(jobs(shop), jobs(shop))
    (group,), (choice,) = await rows(shop, ExperimentAssignment), await rows(shop, StrategyChoice)
    again = assign(
        ControlSettings(shop.account_id),
        purchase_id=str(group.purchase_id),
        secret=KEY,
        now=at(DECIDED),
    )
    assert (group.draw, group.arm, group.control_ppm) == (again.draw, "contacted", 0)
    assert (group.price_minor, group.assigned_at) == (AMOUNT, at(DECIDED))
    assert not group.in_force and not choice.in_force
    assert (choice.state, choice.why_fixed) == ("fixed", "set_by_shop")
    assert (choice.drawn, choice.drawn_ppm, choice.policy_answer) == (LINK.key, ONE, "allow")
    assert (choice.settings_used["version"], choice.settings_used["floor_ppm"]) == (0, 50_000)
    # Only what the product can carry out today.
    assert choice.cause == "unclear"
    assert dict(choice.options) == {LINK.key: ONE, NO_CONTACT.key: 0}
    assert choice.recovery_decision_id == decision_id

    # The same decision again, and at the same time from two places.
    async def once() -> None:
        async with shop.sessions.begin() as session:
            await record_choice(session, decision_id, at(DECIDED))

    await asyncio.gather(once(), once(), once())
    assert [row.id for row in await rows(shop, ExperimentAssignment)] == [group.id]
    assert [row.id for row in await rows(shop, StrategyChoice)] == [choice.id]


@pytest.mark.asyncio
async def test_two_workers_at_the_same_moment_store_one_draw(shop: Shop) -> None:
    decision_id = await decided(shop)

    async def once() -> None:
        async with shop.sessions.begin() as session:
            await record_choice(session, decision_id, at(DECIDED))

    await asyncio.gather(*(once() for _ in range(5)))
    assert len(await rows(shop, ExperimentAssignment)) == len(await rows(shop, StrategyChoice)) == 1


@pytest.mark.asyncio
async def test_without_the_key_nobody_is_drawn(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    use_key(monkeypatch, None)
    await decided(shop)
    assert await jobs(shop) >= 1
    assert await rows(shop, ExperimentAssignment) == await rows(shop, StrategyChoice) == []


def whole_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """Everything that C1 can choose from, as if the product could already carry it out."""
    real = learning.options_of_case

    async def more(*given: Any, **named: Any) -> Any:
        found = await real(*given, **named)
        return replace(found, allowed=LIST) if found and found.allowed else found

    monkeypatch.setattr(learning, "options_of_case", more)


async def actions(shop: Shop) -> list[tuple[str, str]]:
    async with shop.sessions() as session:
        found = await session.execute(
            select(RecoveryAction.action_type, RecoveryAction.status)
            .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
            .where(RecoveryCase.purchase_id == (await shop.purchase()).id)
            .order_by(RecoveryAction.sequence_number)
        )
        return [tuple(row) for row in found]


@pytest.mark.asyncio
async def test_a_control_group_in_the_shadow_leaves_nobody_alone(shop: Shop) -> None:
    await decided(shop)
    before = await actions(shop)
    # The draw is fixed by key and purchase. Take a generation in which it says "control".
    purchase_id = str((await shop.purchase()).id)
    generation = next(
        number
        for number in range(2, 99)
        if assign(
            ControlSettings(shop.account_id, 500_000, number),
            purchase_id=purchase_id,
            secret=KEY,
            now=at(0),
        ).group
        == "control"
    )
    await set_up(shop, control_ppm=500_000, generation=generation)
    await jobs(shop)
    (group,), (choice,) = await rows(shop, ExperimentAssignment), await rows(shop, StrategyChoice)
    assert (group.arm, group.in_force, choice.arm) == ("control", False, "control")
    assert (dict(choice.options), choice.drawn, choice.draw) == ({}, None, None)
    assert await actions(shop) == before
    assert ("create_payment_link", "allowed") in before


@pytest.mark.asyncio
async def test_settings_of_later_do_not_change_an_earlier_draw(shop: Shop) -> None:
    await decided(shop)
    await set_up(shop, control_ppm=500_000, generation=2, changed_at=at(DECIDED + 1))
    await jobs(shop, 60)
    (group,) = await rows(shop, ExperimentAssignment)
    assert (group.control_ppm, group.arm) == (0, "contacted")


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["payment_lab", "invented", "begun"])
async def test_who_cannot_be_compared_is_never_drawn(shop: Shop, why: str) -> None:
    await decided(shop)
    if why == "payment_lab":
        await shop.add_lab_run()
    async with shop.sessions.begin() as session:
        if why == "invented":
            for event in await session.scalars(
                select(WebhookEvent).where(WebhookEvent.account_id == shop.account_id)
            ):
                event.payload = event.payload | {
                    "reclaimrail_evidence_source": "controlled_synthetic"
                }
        if why == "begun":
            await session.execute(
                update(RecoveryAction)
                .where(
                    RecoveryAction.recovery_case_id.in_(
                        select(RecoveryCase.id).where(
                            RecoveryCase.purchase_id == (await shop.purchase()).id
                        )
                    ),
                    RecoveryAction.action_type == "create_payment_link",
                )
                .values(completed_at=at(DECIDED - 5))
            )
    await jobs(shop)
    assert await rows(shop, ExperimentAssignment) == []


async def true_diagnosis(session: AsyncSession, purchase_id: UUID) -> FailureDiagnosis:
    """About the facts as they are stored at the decision, so that it still counts then."""
    _, stored = await payment_intelligence.load_with_downtimes(
        session, purchase_id=purchase_id, as_of=at(DECIDED)
    )
    return diagnosis(
        purchase_id,
        rules_version=payment_intelligence.RULES_VERSION,
        table_version=payment_intelligence.TABLE_VERSION,
        facts_sha256=payment_intelligence.facts_sha256(stored),
    )


@pytest.mark.asyncio
async def test_a_stored_diagnosis_gives_the_cause_and_its_hint(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole_list(monkeypatch)
    await decided(shop)
    purchase = await shop.purchase()
    async with shop.sessions.begin() as session:
        session.add(await true_diagnosis(session, purchase.id))
        await session.flush()
        # Known only after the decision.
        session.add(
            diagnosis(
                purchase.id,
                number=2,
                as_of=at(DECIDED + 1),
                facts_sha256="c" * 64,
                causes=["risk_check"],
            )
        )
    await jobs(shop)
    (choice,) = await rows(shop, StrategyChoice)
    assert choice.cause == "wrong_details"
    assert list(sorted(dict(choice.options))) == sorted(
        (LINK.key, DETAILS.key, NO_CONTACT.key, LATER.key)
    )
    # The value table stands beside the rule and says that it knows nothing yet.
    assert choice.value_status == "NOT_CALIBRATED"
    assert choice.wins == [2000, 0, 0, 0]
    assert choice.beliefs[DETAILS.key] == {
        "alpha": 1.0,
        "beta": 1.0,
        "outcomes": 0,
        "outcomes_in_group": 0,
        "unknown": 0,
        "value_minor": AMOUNT / 2,
    }
    async with shop.sessions() as session:
        (kept,) = await session.scalars(
            select(OptionBelief).where(OptionBelief.account_id == shop.account_id)
        )
    assert (kept.cause, kept.band) == ("wrong_details", "1000_to_9999")
    assert set(kept.beliefs) == set(dict(choice.options))


@pytest.mark.asyncio
async def test_a_choice_that_fails_does_not_take_the_draw_with_it(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("a mistake in the choice")

    monkeypatch.setattr(learning, "decide_strategy", broken)
    await assigned(shop)
    assert await rows(shop, StrategyChoice) == []
    async with shop.sessions() as session:
        found = await measure_shop(session, shop.account_id, as_of=at(60))
    assert (found.without_choice, found.shadow["contacted"].assigned) == (1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["paid", "link_is_out", "join_is_open"])
async def test_what_happened_since_the_decision_stops_the_choice_and_never_the_draw(
    shop: Shop, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A purchase that left the groups because it was paid quickly would falsify them."""
    await decided(shop)
    if why == "paid":
        await shop.webhook("b", "captured", 30.5)
    if why == "link_is_out":
        real = learning.options_of_case

        async def done(*given: Any, **named: Any) -> Any:
            found = await real(*given, **named)
            return replace(found, guardrails=("duplicate_payment_link",))

        monkeypatch.setattr(learning, "options_of_case", done)
    if why == "join_is_open":
        other = f"order_x{shop.order_id[-20:]}"
        await shop.webhook("x", "failed", 1, order_id=other)
        async with shop.sessions.begin() as session:
            await session.execute(
                update(Purchase)
                .where(Purchase.provider_reference == other)
                .values(joined_into_id=(await shop.purchase()).id)
            )
    await jobs(shop)
    assert len(await rows(shop, ExperimentAssignment)) == 1
    found = await rows(shop, StrategyChoice)
    if why == "paid":
        assert [(row.options, row.drawn, row.policy_answer) for row in found] == [([], None, None)]
    else:
        assert found == []


def test_the_switch_finds_both_parts_and_is_off() -> None:
    assert not Settings.model_fields["shadow_learning_enabled"].default
    assert shadow_parts._load(*shadow_parts.LEARNING) == {
        "after_decision": learning.after_decision,
        "learning_every_hour": learning.learning_every_hour,
    }


# --- Exploring, learned and the strategist: stored, never in force. ------------------------------

LIST = (LINK, DETAILS, NO_CONTACT, LATER)
# 40% of the customers with the hint pay, 10% of all others. Invented for these tests.
SEEN = Taught(
    tuple(
        Observation(
            f"{option.key}-{number}",
            "wrong_details",
            "1000_to_9999",
            dict.fromkeys((item.key for item in LIST), ONE // 4),
            option.key,
            number < (40 if option == DETAILS else 10),
        )
        for option in LIST
        for number in range(100)
    ),
    400,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["exploring", "learned"])
async def test_no_state_leaves_the_fixed_rule_while_nothing_was_in_force(
    shop: Shop, state: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_up(shop, state=state, allowed_state=state, allowed_by="owner", allowed_at=at(-1))
    await decided(shop)
    await jobs(shop)
    (choice,) = await rows(shop, StrategyChoice)
    assert (choice.state, choice.why_fixed) == ("fixed", "too_few_finished_outcomes")


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["exploring", "learned"])
async def test_every_state_is_stored_with_exactly_its_probabilities(
    shop: Shop, state: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def taught(*_: Any) -> Taught:
        return SEEN

    monkeypatch.setattr(learning, "load_taught", taught)
    whole_list(monkeypatch)
    await set_up(shop, state=state, allowed_state=state, allowed_by="owner", allowed_at=at(-1))
    await decided(shop)
    async with shop.sessions.begin() as session:
        session.add(await true_diagnosis(session, (await shop.purchase()).id))
    before = await actions(shop)
    await jobs(shop)
    (choice,) = await rows(shop, StrategyChoice)
    assert (choice.state, choice.why_fixed, choice.failed) == (state, None, None)
    assert sum(dict(choice.options).values()) == ONE and not choice.in_force
    assert dict(choice.options)[choice.drawn] == choice.drawn_ppm
    # The policy is asked again, and it does not know the hint or the later time.
    asked = "allow" if choice.drawn in {LINK.key, NO_CONTACT.key} else "refused"
    assert choice.policy_answer == asked
    if state == "exploring":
        assert sorted(dict(choice.options).values()) == [50_000, 50_000, 50_000, 850_000]
        assert dict(choice.options)[LINK.key] == 850_000
    else:
        assert dict(choice.options)[DETAILS.key] > 840_000
    assert choice.beliefs[DETAILS.key]["outcomes"] == 100
    assert choice.beliefs[DETAILS.key]["value_minor"] > choice.beliefs[LINK.key]["value_minor"]
    assert await actions(shop) == before


@dataclass
class Saved:
    """Gives one saved answer and keeps what was shown."""

    option: str | None
    evidence: str | None = None
    asked: list[Packet] = field(default_factory=list)

    async def propose(self, packet: Packet) -> str:
        self.asked.append(packet)
        if self.option is None:
            raise TimeoutError
        cited = self.evidence or packet.evidence[0].evidence_id
        return json.dumps(
            {"option": self.option, "reasons": ["cause_fits_hint"], "evidence_ids": [cited]}
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("saved", "seen", "ruling"),
    [
        (Saved(DETAILS.key), SEEN, "accepted"),
        (Saved(DETAILS.key), Taught(), "option_has_too_few_outcomes"),
        (Saved("another/way/out"), SEEN, "option_not_on_the_list"),
        (Saved(DETAILS.key, "made_up"), SEEN, "evidence_was_not_shown"),
        (Saved(None), SEEN, "no_answer"),
    ],
)
async def test_the_strategist_is_stored_beside_the_rule_and_moves_nothing(
    shop: Shop, saved: Saved, seen: Taught, ruling: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def taught(*_: Any) -> Taught:
        return seen

    monkeypatch.setattr(learning, "load_taught", taught)
    whole_list(monkeypatch)
    decision_id = await decided(shop)
    async with shop.sessions.begin() as session:
        session.add(await true_diagnosis(session, (await shop.purchase()).id))
        decision = await session.get_one(RecoveryDecisionRecord, decision_id)
        decision.customer_claims = [
            {"claim": "wants_to_pay", "certainty": "certain", "evidence_id": "statement:1"}
        ]
    async with shop.sessions.begin() as session:
        await record_choice(session, decision_id, at(DECIDED), strategist=saved)
    (choice,) = await rows(shop, StrategyChoice)
    assert (choice.eligible, choice.ruling) == ("a_statement_is_attached", ruling)
    assert choice.strategist_option == saved.option
    # The rule decides, and no coin was thrown.
    assert (choice.state, choice.drawn, choice.drawn_ppm) == ("fixed", LINK.key, ONE)
    assert choice.half is None and choice.failed is None
    (packet,) = saved.asked
    assert {item.kind for item in packet.evidence} == {"cause", "customer_claim"}
    assert shop.order_id not in repr(packet) and str(AMOUNT) not in repr(packet)


@pytest.mark.asyncio
async def test_the_product_passes_no_strategist(shop: Shop) -> None:
    await decided(shop)
    await jobs(shop)
    (choice,) = await rows(shop, StrategyChoice)
    assert (choice.ruling, choice.eligible, choice.strategist_option) == (
        "not_eligible",
        None,
        None,
    )


# --- What became of it. --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_everybody_waits_equally_long_and_a_payment_without_us_counts(shop: Shop) -> None:
    group = await assigned(shop)
    await shop.webhook("b", "captured", 2 * DAY)
    await hour(shop, 7.99)
    assert await results(shop) == []
    await hour(shop, 8)
    await hour(shop, 8)
    await hour(shop, 9)
    (row,) = await rows(shop, PurchaseOutcome)
    assert (row.result, row.kept_minor, row.version) == ("paid", AMOUNT, 1)
    assert row.due_at == row.read_at == group.assigned_at + timedelta(days=8)
    async with shop.sessions() as session:
        found = await measure_shop(session, shop.account_id, as_of=at(10 * DAY))
    assert found.through_us == (), "there is no credit, and the payment is counted all the same"
    assert found.shadow["contacted"].paid == 1


@pytest.mark.asyncio
async def test_no_payment_a_late_one_and_an_open_one_are_three_things(shop: Shop) -> None:
    await assigned(shop)
    await hour(shop, 8)
    assert await results(shop) == [(1, "not_paid", 0)]
    # Paid after the window: the sale is real, and it does not belong to this outcome.
    await shop.webhook("late", "captured", DECIDED + 7.5 * DAY)
    await hour(shop, 9)
    assert await results(shop) == [(1, "not_paid", 0)]


@pytest.mark.asyncio
async def test_a_report_that_comes_too_late_makes_a_new_version(shop: Shop) -> None:
    await assigned(shop)
    await shop.webhook("b", "authorized", DAY)
    await hour(shop, 8)
    assert await results(shop) == [(1, "unknown", 0)], "authorised is not paid and not unpaid"
    await shop.webhook("b", "captured", 1.1 * DAY)
    await hour(shop, 9)
    assert await results(shop) == [(1, "unknown", 0), (2, "paid", AMOUNT)]


async def refund(shop: Shop, name: str, total: int, minute: float) -> None:
    whole = total == AMOUNT
    await shop.webhook(
        name,
        "refunded" if whole else "captured",
        minute,
        extra={"amount_refunded": total, "created_at": int(at(DAY).timestamp())},
    )


@pytest.mark.asyncio
async def test_a_return_takes_the_success_back_step_by_step(shop: Shop) -> None:
    await assigned(shop)
    await shop.webhook("b", "captured", DAY)
    await hour(shop, 8)
    await refund(shop, "b", 100_000, 12 * DAY)
    await hour(shop, 13)
    await refund(shop, "b", AMOUNT, 20 * DAY)
    await hour(shop, 21)
    await hour(shop, 22)
    assert await results(shop) == [
        (1, "paid", AMOUNT),
        (2, "paid", AMOUNT - 100_000),
        (3, "returned", 0),
    ]


@pytest.mark.asyncio
async def test_giving_back_a_double_payment_is_no_return_of_the_sale(shop: Shop) -> None:
    await assigned(shop)
    await shop.webhook("b", "captured", DAY)
    await shop.webhook("c", "captured", DAY + 5)
    await refund(shop, "c", AMOUNT, 3 * DAY)
    await hour(shop, 8)
    assert await results(shop) == [(1, "paid", AMOUNT)]


@pytest.mark.asyncio
async def test_two_workers_and_a_late_hour_store_each_version_once(shop: Shop) -> None:
    await assigned(shop)
    await shop.webhook("b", "captured", DAY)
    await asyncio.gather(*(hour(shop, 8 + number / 24) for number in range(4)))
    assert await results(shop) == [(1, "paid", AMOUNT)]
    await refund(shop, "b", AMOUNT, 9 * DAY)
    await asyncio.gather(*(hour(shop, 10 + number / 24) for number in range(4)))
    # An hour from before that failed and is tried again now.
    await hour(shop, 9.5)
    assert await results(shop) == [(1, "paid", AMOUNT), (2, "returned", 0)]


@pytest.mark.asyncio
async def test_a_worker_that_failed_reads_the_same_outcomes_later(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await assigned(shop)
    await shop.webhook("b", "captured", DAY)
    whole = reader.load_payments
    broken = True

    async def once_broken(*given: Any) -> Any:
        if broken:
            raise RuntimeError("the worker was stopped")
        return await whole(*given)

    monkeypatch.setattr(reader, "load_payments", once_broken)
    due = DECIDED + 8 * DAY + 60
    await jobs(shop, due)
    assert await results(shop) == []
    async with shop.sessions() as session:
        (job,) = await session.scalars(
            select(ShadowJob).where(ShadowJob.part == "learning_every_hour", ShadowJob.tries > 0)
        )
    assert (job.tries, job.done_at, job.last_error) == (1, None, "RuntimeError")
    broken = False
    await jobs(shop, due + 2)
    assert await results(shop) == [(1, "paid", AMOUNT)]
    assert (await shop.purchase()).status == "paid"


@pytest.mark.asyncio
async def test_one_purchase_with_impossible_records_does_not_stop_the_others(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await assigned(shop)

    def impossible(*_: Any, **__: Any) -> None:
        raise ValueError("More was returned than was paid")

    monkeypatch.setattr(reader, "money_of", impossible)
    await hour(shop, 8)
    assert await results(shop) == [(1, "unknown", 0)]


async def changed_at(shop: Shop, minute: float) -> None:
    """The times that the clock of the database would have given at that minute."""
    async with shop.sessions.begin() as session:
        for model in (Purchase, PaymentAttempt):
            await session.execute(
                update(model)
                .where(model.account_id == shop.account_id)
                .values(updated_at=at(minute))
            )


@pytest.mark.asyncio
async def test_a_return_during_a_long_outage_is_found_afterwards(shop: Shop) -> None:
    await assigned(shop)
    await shop.webhook("b", "captured", DAY)
    await jobs(shop, DECIDED + 8 * DAY + 60)
    assert await results(shop) == [(1, "paid", AMOUNT)]
    await refund(shop, "b", AMOUNT, 9 * DAY)
    await changed_at(shop, 9 * DAY)
    # Nothing ran for ten days. The first hour is marked as done before its part looks.
    await jobs(shop, DECIDED + 19 * DAY)
    assert (await results(shop))[-1] == (2, "returned", 0)


@pytest.mark.asyncio
async def test_a_change_that_was_on_its_way_during_the_reading_is_found(shop: Shop) -> None:
    await assigned(shop)
    await hour(shop, 8)
    await shop.webhook("b", "captured", DAY)
    # Its batch began before the reading and ended after it.
    await changed_at(shop, DECIDED + 8 * DAY - 20)
    await hour(shop, 9)
    assert await results(shop) == [(1, "not_paid", 0), (2, "paid", AMOUNT)]


@pytest.mark.asyncio
async def test_a_payment_that_only_the_link_names_is_not_called_unpaid(shop: Shop) -> None:
    await assigned(shop)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == shop.order_id)
            .values(
                status="paid",
                paid_at=at(3 * DAY),
                paid_source="recovery_link",
                paid_provider_payment_id="pay_never_seen",
            )
        )
    await shop.webhook("late", "captured", DECIDED + 7.5 * DAY)
    await hour(shop, 8)
    assert await results(shop) == [(1, "unknown", 0)]
    async with shop.sessions() as session:
        found = await measure_shop(session, shop.account_id, as_of=at(9 * DAY))
    assert found.payment_missing == {"control": 0, "contacted": 1}


def test_every_hour_goes_on_where_the_last_one_stopped() -> None:
    ids = sorted(uuid4() for _ in range(reader.AT_ONCE * 7 + 13))
    seen = {one for number in range(9) for one in reader.turn(ids, at(60 * number))}
    assert seen == set(ids)
    assert len(reader.turn(ids, at(0))) == reader.AT_ONCE
    assert reader.turn(ids[:5], at(0)) == ids[:5]


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["gave_up", "never_noted"])
async def test_a_draw_that_was_lost_is_made_up_and_is_the_same(
    shop: Shop, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise contacted purchases, which alone have a choice, would be lost more often."""
    decision_id = await decided(shop)
    if why == "gave_up":

        async def slow(*_: Any, **__: Any) -> None:
            await asyncio.sleep(30)

        monkeypatch.setattr(shadow_parts, "SECONDS_FOR_A_PART", 0.3)
        monkeypatch.setattr(learning, "decide_strategy", slow)
        for minute in (31, 33, 40, 60, 125):
            await jobs(shop, minute)
        async with shop.sessions() as session:
            (job,) = await session.scalars(
                select(ShadowJob).where(ShadowJob.subject_id == decision_id)
            )
        assert (job.tries, job.done_at, job.last_error) == (5, None, "TimeoutError")
        monkeypatch.setattr(shadow_parts, "SECONDS_FOR_A_PART", 5)
    else:
        async with shop.sessions.begin() as session:
            await session.execute(delete(ShadowJob).where(ShadowJob.subject_id == decision_id))
    assert await rows(shop, ExperimentAssignment) == []
    await jobs(shop, DECIDED + 180)
    (group,) = await rows(shop, ExperimentAssignment)
    same = assign(
        ControlSettings(shop.account_id),
        purchase_id=str(group.purchase_id),
        secret=KEY,
        now=at(DECIDED),
    )
    assert (group.draw, group.arm, group.assigned_at) == (same.draw, "contacted", at(DECIDED))
    assert await rows(shop, StrategyChoice) == [], "a choice is not made up afterwards"
    await jobs(shop, DECIDED + 240)
    assert len(await rows(shop, ExperimentAssignment)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["draw_missed", "refresh_beliefs"])
async def test_other_work_of_the_hour_never_costs_an_outcome(
    shop: Shop, broken: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await assigned(shop)

    async def fails(session: Any, **_: Any) -> None:
        # An error of the database, which ends a transaction that is not protected.
        await session.execute(select(literal(1) / func.char_length("")))

    fails.__name__ = broken
    monkeypatch.setattr(learning, broken, fails)
    await jobs(shop, DECIDED + 8 * DAY + 60)
    assert await results(shop) == [(1, "not_paid", 0)]


@pytest.mark.asyncio
async def test_a_payment_does_not_wait_while_a_choice_is_worked_out(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    decision_id = await decided(shop)
    working, go_on = asyncio.Event(), asyncio.Event()
    whole = learning.decide_strategy

    async def waits(*given: Any, **named: Any) -> Any:
        working.set()
        await go_on.wait()
        return await whole(*given, **named)

    monkeypatch.setattr(learning, "decide_strategy", waits)

    async def draw() -> None:
        async with shop.sessions.begin() as session:
            await record_choice(session, decision_id, at(DECIDED))

    task = asyncio.create_task(draw())
    await working.wait()
    async with asyncio.timeout(5):
        await shop.webhook("b", "captured", 40)
    go_on.set()
    await task
    assert len(await rows(shop, StrategyChoice)) == 1
    assert (await shop.purchase()).status == "paid"


@pytest.mark.asyncio
async def test_a_purchase_that_does_not_exist_any_more_is_unknown_and_counted(shop: Shop) -> None:
    gone = uuid4()
    async with shop.sessions.begin() as session:
        session.add(
            ExperimentAssignment(
                purchase_id=gone,
                account_id=shop.account_id,
                generation=1,
                arm="contacted",
                control_ppm=0,
                draw=5,
                price_minor=AMOUNT,
                currency="INR",
                assigned_at=at(DECIDED),
            )
        )
    try:
        await hour(shop, 8)
        async with shop.sessions() as session:
            found = await measure_shop(session, shop.account_id, as_of=at(9 * DAY))
        assert (found.shadow["contacted"].unknown, found.overdue) == (1, 0)
    finally:
        async with shop.sessions.begin() as session:
            for model in (PurchaseOutcome, ExperimentAssignment):
                await session.execute(delete(model).where(model.purchase_id == gone))


# --- Several orders that are one purchase. -------------------------------------------------------


async def join(shop: Shop, order_id: str) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference == order_id)
            .values(joined_into_id=(await shop.purchase()).id, joined_at=at(DAY))
        )


@pytest.mark.asyncio
async def test_a_payment_on_a_joined_order_counts_for_the_one_draw(shop: Shop) -> None:
    await assigned(shop)
    other = f"order_x{shop.order_id[-20:]}"
    await shop.webhook("b", "captured", DAY, order_id=other)
    await hour(shop, 8)
    assert await results(shop) == [(1, "not_paid", 0)]
    # Long before the reading. The clock of the database is ahead of the times of these tests.
    async with shop.sessions.begin() as session:
        for model in (Purchase, PaymentAttempt):
            await session.execute(
                update(model).where(model.account_id == shop.account_id).values(updated_at=at(DAY))
            )
    async with shop.sessions() as session:
        assert await reader._take(session, at(DECIDED + 9 * DAY)) == [], "nothing changed"
    await join(shop, other)
    await hour(shop, 9)
    assert (await results(shop))[-1] == (2, "paid", AMOUNT)
    async with shop.sessions() as session:
        found = await measure_shop(session, shop.account_id, as_of=at(10 * DAY))
    assert sum(found.joined_unresolved_shadow.values()) == 0


async def second_draw(shop: Shop, *, in_force: bool = False) -> None:
    other = f"order_x{shop.order_id[-20:]}"
    await shop.webhook("x", "failed", 1, order_id=other)
    async with shop.sessions.begin() as session:
        purchase = (
            await session.scalars(select(Purchase).where(Purchase.provider_reference == other))
        ).one()
        session.add(
            ExperimentAssignment(
                purchase_id=purchase.id,
                account_id=shop.account_id,
                generation=1,
                arm="contacted",
                control_ppm=0,
                draw=5,
                price_minor=AMOUNT,
                currency="INR",
                assigned_at=at(2),
            )
        )
    await join(shop, other)


@pytest.mark.asyncio
async def test_two_draws_for_one_purchase_are_flagged_and_none_is_chosen(shop: Shop) -> None:
    await assigned(shop)
    await second_draw(shop)
    await hour(shop, 8.5)
    assert len(await rows(shop, ExperimentAssignment)) == 2, "both draws stay as they were"
    assert len(await rows(shop, PurchaseOutcome)) == 2
    async with shop.sessions() as session:
        found = await measure_shop(session, shop.account_id, as_of=at(10 * DAY))
    assert found.joined_unresolved_shadow == {"control": 0, "contacted": 2}
    assert "not decided" in str(found.as_record()["joined_unresolved_says"])


@pytest.mark.asyncio
async def test_a_joined_purchase_is_never_drawn_a_second_time(shop: Shop) -> None:
    decision_id = await decided(shop)
    await second_draw(shop)
    async with shop.sessions.begin() as session:
        await record_choice(session, decision_id, at(DECIDED))
    assert len(await rows(shop, ExperimentAssignment)) == 1


# --- From the tables to an estimate. -------------------------------------------------------------


async def pretend_in_force(session: Any) -> None:
    """The product cannot do this: the database refuses it. Taken back at the end of the test."""
    for table in ("experiment_assignments", "strategy_choices"):
        await session.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT ck_{table}_shadow"))


def many(
    shop: Shop, decision_id: UUID, *, arm: str, paid: int, of: int, in_force: bool
) -> Sequence[Any]:
    """Purchases of one group, with outcome and choice, in the order the database wants."""
    purchases, others = [], []
    for number in range(of):
        purchase_id = uuid4()
        purchases.append(
            Purchase(
                id=purchase_id,
                provider="razorpay",
                reference_type="order",
                provider_reference=f"order_{purchase_id.hex}",
                account_id=shop.account_id,
                amount_minor=50_000,
                currency="INR",
            )
        )
        control = arm == "control"
        others.append(
            ExperimentAssignment(
                purchase_id=purchase_id,
                account_id=shop.account_id,
                generation=1,
                arm=arm,
                control_ppm=500_000,
                draw=0 if control else ONE - 1,
                price_minor=50_000,
                currency="INR",
                in_force=in_force,
                assigned_at=at(0),
            )
        )
        good = number < paid
        others.append(
            PurchaseOutcome(
                purchase_id=purchase_id,
                version=1,
                result="paid" if good else "not_paid",
                kept_minor=50_000 if good else 0,
                price_minor=50_000,
                currency="INR",
                due_at=at(8 * DAY),
                read_at=at(8 * DAY),
            )
        )
        if not control:
            others.append(
                StrategyChoice(
                    purchase_id=purchase_id,
                    recovery_decision_id=decision_id,
                    account_id=shop.account_id,
                    version="recovery-strategy-v1",
                    arm=arm,
                    state="exploring",
                    cause="wrong_details",
                    amount_minor=50_000,
                    options=[[LINK.key, ONE // 2], [DETAILS.key, ONE // 2]],
                    settings_used={},
                    fixed_option=LINK.key,
                    drawn=DETAILS.key,
                    drawn_ppm=ONE // 2,
                    draw=ONE - 1,
                    beliefs={},
                    wins=[],
                    basis="a" * 64,
                    value_status="NOT_CALIBRATED",
                    ruling="not_eligible",
                    in_force=in_force,
                    chosen_at=at(0),
                )
            )
    return [purchases, others]


@pytest.mark.asyncio
@pytest.mark.parametrize("in_force", [False, True])
async def test_only_groups_in_force_reach_the_estimate_and_the_learning(
    shop: Shop, in_force: bool
) -> None:
    decision_id = await decided(shop)
    async with shop.sessions() as session:
        await pretend_in_force(session)
        for arm, paid in (("control", 20), ("contacted", 80)):
            for part in many(shop, decision_id, arm=arm, paid=paid, of=200, in_force=in_force):
                session.add_all(part)
                await session.flush()
        found = await measure_shop(session, shop.account_id, as_of=at(10 * DAY))
        taught = await learning.load_taught(session, shop.account_id)
        record = json.loads(json.dumps(found.as_record()))
        if not in_force:
            # A large difference, and not a word about it: both groups were treated alike.
            assert found.extra == () and taught == Taught()
            assert record["extra_money_says"] == "Not measured against a control group."
            assert [found.shadow[arm].paid for arm in ("control", "contacted")] == [20, 80]
            await session.rollback()
            return
        (extra,) = found.extra
        assert extra.finding is Finding.MORE
        assert extra.share is not None and extra.share.whole.middle == pytest.approx(0.3)
        assert extra.money_minor is not None
        assert extra.money_minor.middle == pytest.approx(0.3 * 200 * 50_000)
        assert found.shadow["contacted"].assigned == found.shadow["control"].assigned == 0
        assert (taught.finished, len(taught.observations)) == (200, 200)
        assert sum(bool(item.success) for item in taught.observations) == 80

        # A return that comes later takes one success back everywhere.
        returned = next(item for item in taught.observations if item.success)
        session.add(
            PurchaseOutcome(
                purchase_id=UUID(returned.purchase_id),
                version=2,
                result="returned",
                kept_minor=0,
                price_minor=50_000,
                currency="INR",
                due_at=at(8 * DAY),
                read_at=at(12 * DAY),
            )
        )
        await session.flush()
        taught = await learning.load_taught(session, shop.account_id)
        assert sum(bool(item.success) for item in taught.observations) == 79
        await learning._store_beliefs(
            session, shop.account_id, "wrong_details", "below_1000", {}, at(9 * DAY)
        )
        await session.execute(
            update(OptionBelief)
            .where(OptionBelief.account_id == shop.account_id)
            .values(beliefs={LINK.key: {}, DETAILS.key: {}})
        )
        await learning.refresh_beliefs(session, now=at(13 * DAY))
        (kept,) = await session.scalars(
            select(OptionBelief)
            .where(OptionBelief.account_id == shop.account_id)
            .execution_options(populate_existing=True)
        )
        assert kept.beliefs[DETAILS.key]["outcomes"] == 200
        assert kept.beliefs[DETAILS.key]["alpha"] == pytest.approx(80)
        assert kept.beliefs[DETAILS.key]["beta"] == pytest.approx(122)

        # Two draws of one purchase leave the estimate and the learning, and are counted.
        first, second = (UUID(item.purchase_id) for item in taught.observations[-2:])
        await session.execute(
            update(Purchase)
            .where(Purchase.id == second)
            .values(joined_into_id=first, joined_at=at(DAY))
        )
        session.expire_all()
        found = await measure_shop(session, shop.account_id, as_of=at(14 * DAY))
        assert found.joined_unresolved_in_force == {"control": 0, "contacted": 2}
        assert found.extra[0].contacted.assigned == 198
        assert (await learning.load_taught(session, shop.account_id)).finished == 198
        await session.rollback()


@pytest.mark.asyncio
async def test_the_database_still_refuses_a_group_in_force(shop: Shop) -> None:
    async with shop.sessions() as session:
        kept = await session.scalar(
            select(func.count())
            .select_from(text("pg_constraint"))
            .where(
                text(
                    "conname IN ('ck_experiment_assignments_shadow', 'ck_strategy_choices_shadow')"
                )
            )
        )
    assert kept == 2


@pytest.mark.asyncio
async def test_the_report_names_what_is_missing(shop: Shop) -> None:
    await assigned(shop)
    async with shop.sessions() as session:
        early = await measure_shop(session, shop.account_id, as_of=at(DAY))
        late = await measure_shop(session, shop.account_id, as_of=at(9 * DAY))
        nobody = await measure_shop(session, "acc_nobody", as_of=at(DAY))
    assert (early.overdue, late.overdue) == (0, 1)
    assert late.shadow["contacted"].waiting == 1
    assert nobody.extra == () and nobody.shadow["control"].assigned == 0
    assert nobody.as_record()["extra_money_says"] == "Not measured against a control group."


# --- Beside the diagnosis of B2. -----------------------------------------------------------------


def both(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, *, diagnosis: bool = True, learn: bool = True
) -> None:
    """The real switches and the real files, as the worker finds them."""
    found = Settings(
        _env_file=None, shadow_diagnosis_enabled=diagnosis, shadow_learning_enabled=learn
    )
    monkeypatch.setattr(shadow_parts, "PARTS", None)
    monkeypatch.setattr(shadow_parts, "get_settings", lambda: found)
    monkeypatch.setattr(payment_intelligence, "get_settings", lambda: found)


@pytest_asyncio.fixture
async def clock(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[float]]:
    """The minute at which a job really runs. B2 dates a diagnosis with it."""
    minute = [DECIDED + 0.2]
    monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(minute[0]))
    yield minute
    async with shop.sessions.begin() as session:
        await session.execute(delete(ShadowJob).where(ShadowJob.part == "diagnosis_every_hour"))


@pytest.mark.parametrize("diagnosis", [True, False])
@pytest.mark.parametrize("learn", [True, False])
def test_each_switch_brings_only_its_own_parts(
    shop: Shop, diagnosis: bool, learn: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    both(shop, monkeypatch, diagnosis=diagnosis, learn=learn)
    found = shadow_parts.parts()
    assert (found.after_failed_payment, found.after_downtime_event, found.diagnosis_every_hour) == (
        (
            shadow_diagnosis.after_failed_payment,
            shadow_diagnosis.after_downtime_event,
            shadow_diagnosis.diagnosis_every_hour,
        )
        if diagnosis
        else (None, None, None)
    )
    assert (found.after_decision, found.learning_every_hour) == (
        (learning.after_decision, learning.learning_every_hour) if learn else (None, None)
    )


@pytest.mark.asyncio
async def test_the_cause_that_b2_found_reaches_the_choice(
    shop: Shop, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    both(shop, monkeypatch)
    await shop.webhook("a", "failed", 0)
    clock[0] = 0.2
    await jobs(shop, 1)
    clock[0] = DECIDED + 0.2
    # A second report would be a new fact, and the diagnosis from before it would not count.
    await decided(shop, reported=True)
    await jobs(shop)
    assert [row.causes for row in await rows(shop, FailureDiagnosis)] == [["wrong_details"]]
    (choice,) = await rows(shop, StrategyChoice)
    assert (choice.cause, choice.failed, choice.in_force) == ("wrong_details", None, False)
    assert len(await rows(shop, ExperimentAssignment)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("late", [0.2, 60])
async def test_a_diagnosis_from_after_the_decision_is_not_used(
    shop: Shop, late: float, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A choice made at the decision could not have known it, so the shadow does not claim it."""
    both(shop, monkeypatch)
    await decided(shop)
    clock[0] = DECIDED + late
    await jobs(shop, DECIDED + max(late, 1))
    assert len(await rows(shop, FailureDiagnosis)) == 1
    (choice,) = await rows(shop, StrategyChoice)
    assert (choice.cause, choice.failed) == ("unclear", None)


@pytest.mark.asyncio
async def test_workers_looks_and_a_payment_at_the_same_moment(
    shop: Shop, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two workers with all five parts, the look of the incident worker, and a payment."""
    both(shop, monkeypatch)
    await decided(shop)
    looks = [DiagnosisSweep(shop.sessions, reader_for=None) for _ in range(2)]
    async with asyncio.timeout(30):
        await asyncio.gather(
            jobs(shop),
            jobs(shop),
            *(look.run(now=at(clock[0])) for look in looks),
            shop.webhook("b", "captured", DECIDED + 0.1),
        )
        await jobs(shop, 90)
    assert (await shop.purchase()).status == "paid"
    assert len(await rows(shop, ExperimentAssignment)) == len(await rows(shop, StrategyChoice)) == 1
    numbers = sorted(row.number for row in await rows(shop, FailureDiagnosis))
    assert numbers == list(range(1, len(numbers) + 1)) and numbers
    async with shop.sessions() as session:
        left = await session.scalar(
            select(func.count()).select_from(ShadowJob).where(ShadowJob.done_at.is_(None))
        )
    assert left == 0
    await hour(shop, 8)
    assert await results(shop) == [(1, "paid", AMOUNT)]


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["diagnosis", "learning"])
async def test_a_fault_in_one_part_stays_there(
    shop: Shop, broken: str, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fault(session: Any, *_: Any, **__: Any) -> None:
        await session.execute(select(literal(1) / func.char_length("")))

    if broken == "diagnosis":
        monkeypatch.setattr(payment_intelligence, "diagnose_and_store", fault)
    else:
        monkeypatch.setattr(learning, "assign", fault_now := lambda *_, **__: 1 / 0)
        monkeypatch.setattr(learning, "read_outcomes", fault_now)
    both(shop, monkeypatch)
    await decided(shop)
    before = await actions(shop)
    await jobs(shop)
    diagnosed, drawn = await rows(shop, FailureDiagnosis), await rows(shop, ExperimentAssignment)
    async with shop.sessions() as session:
        failed = {
            job.part for job in await session.scalars(select(ShadowJob).where(ShadowJob.tries > 0))
        }
    if broken == "diagnosis":
        assert (len(diagnosed), len(drawn)) == (0, 1)
        assert failed == {"after_failed_payment", "diagnosis_every_hour"}
        assert (await rows(shop, StrategyChoice))[0].cause == "unclear"
    else:
        assert (len(diagnosed), len(drawn)) == (1, 0)
        assert failed == {"after_decision", "learning_every_hour"}
    assert await actions(shop) == before, "the product goes on as without them"
    await shop.webhook("b", "captured", 40)
    assert (await shop.purchase()).status == "paid"
