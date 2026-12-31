"""Assist: a model may ask for more care, and for nothing else (AR-14, invariant 10).

No model is asked anywhere. The provider is this file, and all gates are handed over by this file
only: in the product none has passed, so there the mode has no effect. That is shown first.
"""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from typing import Any, cast
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text, update

from app.core.config import Settings
from app.db.models.contact_permission import ContactPermission
from app.db.models.customer_message import (
    CustomerMessage,
    CustomerMessageAIJob,
    CustomerMessageReading,
)
from app.db.models.payment_promise import (
    AIPartAnswerRecord,
    AIPartModeRecord,
    NoticedStopReview,
)
from app.domain.customer_messages import explanation
from app.domain.customer_messages.ai_modes import AIMode, AIPart, Gate, GatePass
from app.domain.recovery import RecoveryChannel
from app.integrations.recorded_answers import RecordedTransport
from app.integrations.structured_output import StructuredAnswer
from app.services.ai_part_runtime import ceiling_of, has_use_of
from app.services.contact_permission_service import record_operator_answer
from app.services.customer_message_ai_modes import Gates
from app.services.customer_message_ai_service import (
    JobResult,
    OutsideReader,
    outside_reader,
    reader_from,
)
from app.services.customer_message_service import (
    MessageConflictError,
    MessageFinding,
    list_customer_messages,
    resolve_customer_message,
)
from app.services.noticed_stop_service import list_noticed_stops, review_noticed_stop
from app.services.purchase_evidence import load_ai_statements, load_facts_without_case
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_decision_service import _ai, make_decision
from app.services.recovery_receipt_builder import _messages
from tests.test_customer_message_ai_integration import (
    UNCLEAR,
    FakeProvider,
    Kind,
    choose,
    clean_queue,
    failure,
    job_of,
    money_and_contact,
    say,
    stored,
    work,
)
from tests.test_customer_message_integration import count, resolve
from tests.test_message_reading_entry_integration import quoting
from tests.test_message_shadow_integration import everything_set, rows_of_every_table, tried
from tests.test_purchase_recovery_integration import KEY, Shop, at, shop
from tests.test_safe_core_integration import events_of, run_worker
from tests.test_shop_runtime_integration import Runtime, runtime

__all__ = ["clean_queue", "runtime", "shop", "tried"]
# The rules understand it completely and hold nothing. Only a model could find more in it.
UNDERSTOOD = "The payment failed. Fine, thank you"
MORE = "Fine, thank you"


def every_gate(version: str, *, without: Gate | None = None) -> Gates:
    """Gates that only this test has passed, for exactly this reader. The product has none."""
    given = tuple(
        GatePass(gate, AIPart.MESSAGE_READER, version, "only a test", "only a test", at(0))
        for gate in Gate
        if gate is not without
    )
    return lambda _: given


def assisting(provider: Any, *, without: Gate | None = None) -> OutsideReader:
    version = outside_reader(provider).version
    return outside_reader(provider, gates=every_gate(version, without=without), mode=AIMode.ASSIST)


async def heard(
    shop: Shop,  # noqa: F811
    words: str,
    *steps: object,
    minute: float = 3,
    without: Gate | None = None,
) -> tuple[UUID, OutsideReader, JobResult | None]:
    """One message, the rules, and what the prepared answer of a model adds."""
    outside = assisting(FakeProvider(*steps), without=without)
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, words, minute, ai=True)).message_id
    return message_id, outside, await work(shop, outside, minute + 1)


async def readings(shop: Shop, message_id: UUID) -> dict[str, CustomerMessageReading]:  # noqa: F811
    async with shop.sessions() as session:
        return {
            item.reader: item
            for item in await session.scalars(
                select(CustomerMessageReading).where(
                    CustomerMessageReading.message_id == message_id
                )
            )
        }


async def shown(shop: Shop, message_id: UUID) -> Any:  # noqa: F811
    async with shop.sessions() as session:
        (view,) = [
            item
            for item in await list_customer_messages(
                session, viewed_at=at(6), account_id=shop.account_id, open_only=False
            )
            if item.message_id == message_id
        ]
        return view


# --- In the product: no gate, no request, no effect. ----------------------------------------------


@pytest.mark.asyncio
async def test_with_every_setting_and_a_stored_mode_nobody_is_asked(
    shop: Shop,  # noqa: F811
    tried: list[str],  # noqa: F811
) -> None:
    await shop.failed_case()
    settings = everything_set().model_copy(update={"customer_message_ai_mode": "assist"})
    outside = reader_from(settings)
    assert outside is not None and outside.mode is AIMode.ASSIST
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, UNDERSTOOD, ai=True)).message_id
    await work(shop, outside, 4)
    job = await job_of(shop, message_id)
    assert (job.state, job.attempt_count, tried) == ("fell_back", 0, [])
    assert job.reason == f"gate_missing:{Gate.BUDGET.value}"
    # Contact waited for a model that nobody may ask. That is no answer (T-178).
    assert (await stored(shop, message_id)).review_reasons == ["model_gave_no_answer"]


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", list(Gate))
async def test_one_missing_gate_and_nobody_is_asked(shop: Shop, missing: Gate) -> None:  # noqa: F811
    await shop.failed_case()
    provider = FakeProvider(quoting(("stop_contact", MORE)))
    outside = assisting(provider, without=missing)
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, UNDERSTOOD, ai=True)).message_id
    assert await work(shop, outside, 4) is JobResult.FELL_BACK
    assert provider.prompts == []
    assert (await stored(shop, message_id)).review_reasons == ["model_gave_no_answer"]


@pytest.mark.asyncio
async def test_a_shop_that_chose_shadow_stays_without_an_effect(shop: Shop) -> None:  # noqa: F811
    """The setting of the installation is a ceiling. It moves no shop up."""
    await shop.failed_case()
    outside = assisting(FakeProvider(quoting(("stop_contact", MORE))))
    await choose(shop, outside, AIMode.SHADOW)
    message_id = (await say(shop, UNDERSTOOD, ai=True)).message_id
    assert await work(shop, outside, 4) is JobResult.COMPARED
    assert (await stored(shop, message_id)).review_reasons == []
    job = await job_of(shop, message_id)
    assert job.receipt is not None
    assert (job.receipt["mode"], job.receipt["changed"]) == ("shadow", "nothing")


def settings_that_start(**changes: object) -> Settings:
    return Settings.model_validate(
        {
            "app_env": "test",
            "customer_message_ai_mode": "assist",
            "customer_message_ai_provider": "groq",
            "customer_message_ai_model": "openai/gpt-oss-120b",
            "groq_api_key": "invented-key-of-a-test",
            "razorpay_key_id": "rzp_test_invented",
        }
        | changes
    )


def test_it_is_off_by_default_and_starts_only_beside_test_mode() -> None:
    assert Settings.model_fields["customer_message_ai_mode"].default == "off"
    assert settings_that_start().customer_message_ai_mode == "assist"
    for changes, why in (
        ({"app_env": "production"}, "not for production"),
        ({"razorpay_key_id": "rzp_live_invented"}, "Test Mode key"),
        ({"razorpay_key_id": None}, "Test Mode key"),
        ({"customer_message_ai_provider": None}, "provider is missing"),
        ({"customer_message_ai_model": None}, "model is missing"),
        ({"groq_api_key": None}, "API key"),
    ):
        with pytest.raises(ValidationError, match=why):
            settings_that_start(**changes)


def test_the_setting_lets_only_the_reader_of_messages_assist() -> None:
    settings = settings_that_start()
    assert {part: ceiling_of(part, settings) for part in AIPart} == {
        AIPart.MESSAGE_READER: AIMode.ASSIST,
        AIPart.PROMISE_READER: AIMode.SHADOW,
        AIPart.FAILURE_EXPLANATION: AIMode.OFF,
        AIPart.PURCHASE_INVESTIGATOR: AIMode.OFF,
        AIPart.RECOVERY_STRATEGIST: AIMode.OFF,
    }
    assert not has_use_of(AIPart.MESSAGE_READER, AIMode.RECORDED, settings)


@pytest.mark.asyncio
async def test_no_person_can_switch_it_on_through_the_entry(runtime: Runtime) -> None:  # noqa: F811
    for name, value in settings_that_start():
        if name.startswith("customer_message_ai_") or name in {"groq_api_key", "razorpay_key_id"}:
            setattr(runtime.settings, name, value)
    for part in ("message_reader", "promise_reader"):
        refused = await runtime.act(
            f"/recovery/ai-modes/{part}",
            account_id=runtime.shop.account_id,
            mode="assist",
            expected_version=0,
            operator_id="asha",
            reason="Let us try",
        )
        assert refused.status_code == 409, refused.text
    # A row that nobody was allowed to write shows as off.
    outside = reader_from(runtime.settings)
    assert outside is not None
    await choose(runtime.shop, outside, AIMode.ASSIST)
    (shown_mode,) = [
        item
        for item in (await runtime.look("/recovery/ai-modes"))["modes"]
        if (item["account_id"], item["part"]) == (runtime.shop.account_id, "message_reader")
    ]
    assert (shown_mode["chosen"], shown_mode["in_force"]) == ("assist", "off")


def test_saved_answers_can_never_assist() -> None:
    saved = outside_reader(RecordedTransport(), mode=AIMode.ASSIST)
    assert saved.mode is AIMode.RECORDED
    with pytest.raises(ValueError, match="compares or assists"):
        outside_reader(FakeProvider(), mode=AIMode.LIVE)


@pytest.mark.asyncio
async def test_the_database_keeps_assist_for_the_reader_of_messages_only(shop: Shop) -> None:  # noqa: F811
    outside = assisting(FakeProvider())
    await choose(shop, outside, AIMode.ASSIST)
    for part, mode in (("promise_reader", "assist"), ("message_reader", "live")):
        with pytest.raises(Exception, match="ck_ai_part_modes_not_live"):
            async with shop.sessions.begin() as session:
                session.add(
                    AIPartModeRecord(
                        account_id=f"other-{shop.account_id}",
                        part=part,
                        mode=mode,
                        reader_version=outside.version,
                        changed_at=at(0),
                        changed_by="asha",
                        reason="Let us look",
                        version=1,
                    )
                )


# --- With gates that only this file hands over: it can add care. ----------------------------------


@pytest.mark.asyncio
async def test_a_possible_stop_holds_recovery_and_a_person_decides(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    await shop.allow_contact(1)
    action_id = await shop.plan(case_id)
    permissions = await count(shop, ContactPermission)
    message_id, outside, result = await heard(shop, UNDERSTOOD, quoting(("stop_contact", MORE)))
    message = await stored(shop, message_id)
    assert result is JobResult.COMPARED
    # The AI writes no stop. It asks a person, and until then nothing goes out.
    assert message.contact_stopped is False
    assert await count(shop, ContactPermission) == permissions
    assert (message.review_reasons, message.ai_review_reasons) == (["unsure_stop"],) * 2
    assert (message.pause_state, message.pause_due_at) == ("waiting", at(4) + timedelta(hours=24))
    await run_worker(shop, 5)
    assert "create" not in shop.links.calls
    assert "customer_message_open" in (await shop.action(action_id)).policy_guardrails
    job = await job_of(shop, message_id)
    assert job.receipt is not None
    assert (job.receipt["mode"], job.receipt["changed"]) == ("assist", ["held:unsure_stop"])
    async with shop.sessions() as session:
        noticed = await list_noticed_stops(session, open_only=True, now=at(6), limit=10_000)
        assert message_id in {item.message_id for item in noticed}
        assert (
            await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        ).valid
    assert "customer.message.caution_added" in await events_of(shop, case_id)
    view = await shown(shop, message_id)
    assert view.contact == "waits"
    assert {item.question for item in view.person_decides} == {"read_the_message", "is_it_a_stop"}


@pytest.mark.asyncio
async def test_a_claim_of_payment_asks_razorpay_and_proves_nothing(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    before = await money_and_contact(shop)
    words = "Khaate se rakam nikal gayi lekin booking confirm nahi hui"
    message_id, _, _ = await heard(
        shop, words, quoting(("money_debited", "Khaate se rakam nikal gayi"), languages=["hi-Latn"])
    )
    message = await stored(shop, message_id)
    assert message.payment_check_requested is True
    assert "says_paid" in message.ai_review_reasons
    assert await money_and_contact(shop) == before
    view = await shown(shop, message_id)
    (claim,) = view.explanation.detected
    assert (claim.seen_by, claim.words, claim.confirmed) == (
        "model",
        "Khaate se rakam nikal gayi",
        False,
    )
    assert claim.our_records.startswith("A bank can take money for a failed payment.")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("words", "answer"),
    [
        ("STOP", quoting()),
        ("STOP", quoting(("promise_to_pay", "STOP"))),
        ("I already paid", quoting(("payment_not_made", "I already paid"))),
        ("I want a refund", quoting(("promise_to_pay", "I want a refund"))),
        (UNCLEAR, quoting()),
    ],
)
async def test_nothing_that_the_rules_did_is_taken_back(
    shop: Shop,  # noqa: F811
    words: str,
    answer: object,
) -> None:
    await shop.failed_case()
    await shop.allow_contact(1)
    outside = assisting(FakeProvider(answer))
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, words, ai=True)).message_id
    before, money = await stored(shop, message_id), await money_and_contact(shop)
    assert await work(shop, outside, 4) is JobResult.COMPARED
    after = await stored(shop, message_id)
    assert after.contact_stopped == before.contact_stopped
    assert set(before.review_reasons) <= set(after.review_reasons)
    assert after.payment_check_requested >= before.payment_check_requested
    assert (after.pause_state == "none") <= (before.pause_state == "none")
    assert after.resolved_at is None
    assert await money_and_contact(shop) == money


@pytest.mark.asyncio
async def test_it_changes_only_the_care_of_this_message(shop: Shop) -> None:  # noqa: F811
    """Whatever a model claims: no payment, permission, plan, approval, promise or message."""
    case_id = await shop.failed_case()
    await shop.allow_contact(1)
    await shop.plan(case_id)
    everything = quoting(
        ("payment_made", "The payment"),
        ("stop_contact", MORE),
        ("dispute", "failed"),
        ("promise_to_pay", "payment failed"),
    )
    outside = assisting(FakeProvider(everything))
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, UNDERSTOOD, ai=True)).message_id
    before = await rows_of_every_table(shop)
    assert await work(shop, outside, 4) is JobResult.COMPARED
    after = await rows_of_every_table(shop)
    assert {name for name in after if after[name] != before[name]} <= {
        "customer_messages",
        "customer_message_ai_attempts",
        "customer_message_ai_jobs",
        "customer_message_readings",
        "customer_message_usage",
        "ai_provider_circuits",
        "ai_part_modes",
        "ai_part_answers",
        "recovery_audit_events",
        # A look at the payment was asked for. What it finds, the provider says.
        "payment_truth_reconciliation_states",
    }
    message = await stored(shop, message_id)
    assert set(message.ai_review_reasons) >= {"dispute", "unsure_stop"}
    assert message.contact_stopped is False


# --- In doubt there is no effect, and nothing gets looser. ----------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "step",
    [
        failure(Kind.TIMEOUT),
        failure(Kind.QUOTA_EXHAUSTED, 30),
        failure(Kind.TRANSIENT_PROVIDER),
        "this is no JSON",
        {"claims": "wrong"},
        quoting(("payment_made", "words that the customer never wrote")),
        quoting(("mark_as_paid", MORE)),
    ],
    ids=["timeout", "rate_limit", "unavailable", "no_json", "schema", "invented", "unknown"],
)
async def test_without_a_usable_answer_a_person_reads_the_message(shop: Shop, step: object) -> None:  # noqa: F811
    await shop.failed_case()
    outside = assisting(FakeProvider(step))
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, UNDERSTOOD, ai=True)).message_id
    by_rules = await stored(shop, message_id)
    for minute in (4, 20, 40, 90):
        await work(shop, outside, minute)
    message = await stored(shop, message_id)
    # Contact waited for the model (T-175). Its silence is no "nothing found", so a person looks.
    assert by_rules.review_reasons == []
    assert message.review_reasons == message.ai_review_reasons == ["model_gave_no_answer"]
    assert message.payment_check_requested is by_rules.payment_check_requested
    assert (await job_of(shop, message_id)).state == "fell_back"
    # What the rules hold stays held when the model fails.
    unclear = (await say(shop, UNCLEAR, 100, ai=True)).message_id
    for minute in (101, 120, 140, 190):
        await work(shop, outside, minute)
    assert (await stored(shop, unclear)).review_reasons == ["not_understood"]


class MovedMeanwhile(FakeProvider):
    """Something happens while the model is thinking."""

    def __init__(self, happens: Callable[[], Any]) -> None:
        super().__init__(quoting(("stop_contact", MORE)))
        self.happens = happens

    async def ask(self, **given: Any) -> StructuredAnswer:
        await self.happens()
        return await super().ask(**given)


@pytest.mark.asyncio
@pytest.mark.parametrize("happened", ["switched_off", "changed_again", "gate_taken_back"])
async def test_the_mode_is_asked_again_right_before_the_effect(
    shop: Shop,  # noqa: F811
    happened: str,
) -> None:
    await shop.failed_case()
    gates: list[Gates] = []

    async def happens() -> None:
        if happened == "gate_taken_back":
            gates[0] = lambda _: ()
            return
        changes: dict[str, Any] = {"version": AIPartModeRecord.version + 1}
        if happened == "switched_off":
            changes["mode"] = "off"
        async with shop.sessions.begin() as session:
            await session.execute(
                update(AIPartModeRecord)
                .where(AIPartModeRecord.account_id == shop.account_id)
                .values(changes)
            )

    provider = MovedMeanwhile(happens)
    gates.append(every_gate(outside_reader(provider).version))
    outside = outside_reader(provider, gates=lambda part: gates[0](part), mode=AIMode.ASSIST)
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, UNDERSTOOD, ai=True)).message_id
    await work(shop, outside, 4)
    # Contact waited for an answer that may not count now. No change ends that silently (T-178).
    assert (await stored(shop, message_id)).review_reasons == ["model_gave_no_answer"]
    model = (await readings(shop, message_id))[outside.reader.name]
    assert model.shadow is True


@pytest.mark.asyncio
async def test_a_person_who_was_faster_is_not_overruled(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    ids: list[UUID] = []

    async def happens() -> None:
        await resolve(shop, ids[0], 3.5)

    outside = assisting(MovedMeanwhile(happens))
    await choose(shop, outside, AIMode.ASSIST)
    ids.append((await say(shop, UNCLEAR + ", please no", ai=True)).message_id)
    await work(shop, outside, 4)
    message = await stored(shop, ids[0])
    assert (message.ai_review_reasons, message.pause_state) == ([], "resolved")


@pytest.mark.asyncio
async def test_the_same_message_twice_and_many_workers_give_one_effect(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    outside = assisting(FakeProvider(quoting(("stop_contact", MORE))))
    await choose(shop, outside, AIMode.ASSIST)
    first = await say(shop, UNDERSTOOD, message_id="twice", ai=True)
    again = await say(shop, UNDERSTOOD, message_id="twice", ai=True)
    assert first.message_id == again.message_id
    await asyncio.gather(*(work(shop, outside, 4) for _ in range(4)))
    await work(shop, outside, 5)
    message = await stored(shop, first.message_id)
    assert message.review_reasons == ["unsure_stop"]
    assert (await events_of(shop, case_id)).count("customer.message.caution_added") == 1
    async with shop.sessions() as session:
        jobs = list(
            await session.scalars(
                select(CustomerMessageAIJob).where(
                    CustomerMessageAIJob.message_id == first.message_id
                )
            )
        )
        fates = list(
            await session.scalars(
                select(AIPartAnswerRecord).where(AIPartAnswerRecord.account_id == shop.account_id)
            )
        )
    assert len(jobs) == 1
    assert [(item.mode, item.fate) for item in fates] == [("assist", "used")]


# --- Who said what stays apart. -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_reading_of_a_model_is_never_taken_for_the_reading_of_the_rules(
    shop: Shop,  # noqa: F811
) -> None:
    await shop.failed_case()
    message_id, outside, _ = await heard(shop, UNDERSTOOD, quoting(("payment_made", "The payment")))
    found = await readings(shop, message_id)
    assert {name: item.shadow for name, item in found.items()} == {
        "rules": False,
        outside.reader.name: False,
    }
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        facts = await load_facts_without_case(session, purchase_id=purchase.id, as_of=at(10))
        by_ai = await load_ai_statements(
            session, purchase_id=purchase.id, account_id=shop.account_id, as_of=at(10)
        )
    assert {str(item.kind) for item in facts.statements} == {"payment_not_made"}
    assert {str(item.kind) for item in by_ai} == {"payment_made"}
    view = await shown(shop, message_id)
    assert [claim.kind for claim in view.claims] == ["payment_not_made"]
    assert [item.seen_by for item in view.explanation.detected] == ["rules", "model"]


@pytest.mark.asyncio
async def test_no_other_shop_sees_or_feels_it(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    message_id, _, _ = await heard(shop, UNDERSTOOD, quoting(("stop_contact", MORE)))
    async with shop.sessions() as session:
        assert (
            await list_customer_messages(
                session, viewed_at=at(6), account_id="acc_of_somebody_else", open_only=False
            )
            == []
        )
        touched = await session.scalars(
            select(CustomerMessage.id).where(text("cardinality(ai_review_reasons) > 0"))
        )
        assert message_id in set(touched)


# --- Found by an independent read. ----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["harmless", "stop", "no_stop"])
async def test_reading_alone_does_not_decide_about_a_stop_that_only_a_model_saw(
    shop: Shop,  # noqa: F811
    answer: str,
) -> None:
    case_id = await shop.failed_case()
    await shop.allow_contact(1)
    await shop.plan(case_id)
    message_id, _, _ = await heard(shop, UNDERSTOOD, quoting(("stop_contact", MORE)))
    with pytest.raises(MessageConflictError, match="whether it is a stop"):
        await resolve(shop, message_id, 5)
    assert (await stored(shop, message_id)).resolved_at is None
    async with shop.sessions.begin() as session:
        if answer == "harmless":
            await resolve_customer_message(
                session,
                message_id=message_id,
                operator_id="asha",
                reason="The customer only means the payment",
                resolved_at=at(6),
                finding=MessageFinding.HARMLESS,
            )
        else:
            await review_noticed_stop(
                session,
                message_id=message_id,
                decision="stop" if answer == "stop" else "no_stop",
                operator_id="asha",
                note="Read it with the customer",
                now=at(6),
            )
    view = await shown(shop, message_id)
    assert "is_it_a_stop" not in {item.question for item in view.person_decides}
    assert "whether it is a stop" not in view.explanation.next_step
    if answer != "harmless":
        await resolve(shop, message_id, 7)
    async with shop.sessions() as session:
        review = await session.get_one(NoticedStopReview, message_id)
    assert review.decision == ("stop" if answer == "stop" else "no_stop")


@pytest.mark.asyncio
async def test_reading_alone_does_not_decide_either_if_the_rules_were_unsure_too(
    shop: Shop,  # noqa: F811
) -> None:
    await shop.failed_case()
    words = "Can I stop these messages later if I want?"
    message_id, _, _ = await heard(shop, words, quoting(("stop_contact", "stop these messages")))
    message = await stored(shop, message_id)
    # The rules asked first, so the model added nothing. Its clear stop is still not decided.
    assert "unsure_stop" in message.review_reasons and message.ai_review_reasons == []
    with pytest.raises(MessageConflictError, match="whether it is a stop"):
        await resolve(shop, message_id, 5)


@pytest.mark.asyncio
async def test_the_decision_says_when_only_a_model_holds_the_purchase(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    await shop.allow_contact(1)

    async def changed(minute: float) -> tuple[bool, bool]:
        async with shop.sessions() as session:
            draft = await make_decision(session, recovery_case_id=case_id, as_of=at(minute))
        held = "customer_message_open" in draft.decision.selected.reasons
        return held, bool(_ai(draft, None)["changed_the_decision"])

    assert await changed(2) == (False, False)
    await heard(shop, UNDERSTOOD, quoting(("stop_contact", MORE)))
    assert await changed(5) == (True, True)
    # The rules hold it, too, from here on. The model makes no difference any more.
    await say(shop, "This is fraud, I will complain to my bank", 6)
    assert await changed(7) == (True, False)


@pytest.mark.asyncio
async def test_the_decision_never_says_that_a_silent_model_changed_it(shop: Shop) -> None:  # noqa: F811
    """Contact waits while a model reads, and after no answer came. No model asked for that."""
    case_id = await shop.failed_case()
    outside = assisting(FakeProvider("this is no JSON"))
    await choose(shop, outside, AIMode.ASSIST)
    await say(shop, UNDERSTOOD, ai=True)
    for minute in (4, 6):
        if minute == 6:
            assert await work(shop, outside, 5) is JobResult.FELL_BACK
        async with shop.sessions() as session:
            draft = await make_decision(session, recovery_case_id=case_id, as_of=at(minute))
        assert "customer_message_open" in draft.decision.selected.reasons
        assert _ai(draft, None)["changed_the_decision"] is False


@pytest.mark.asyncio
async def test_the_receipt_says_what_the_model_really_added(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    outside = assisting(
        FakeProvider(
            quoting(("stop_contact", "stop messaging me")), quoting(("stop_contact", MORE))
        )
    )
    await choose(shop, outside, AIMode.ASSIST)
    for minute, words in ((3, "Please stop messaging me"), (5, UNDERSTOOD)):
        await say(shop, words, minute, ai=True)
        await work(shop, outside, minute + 1)
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        said, by_model = await _messages(session, [purchase.id], at(10), [], [])
    entries: Any = said["messages"]
    assert [item["used"] for item in cast("list[dict[str, object]]", by_model)] == [False, True]
    asked_for = [item.get("asked_for_by_a_model") for item in entries]
    assert asked_for == [None, ["unsure_stop"]]


@pytest.mark.asyncio
async def test_a_look_at_the_payment_is_something_that_was_added(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    message_id, _, _ = await heard(shop, "hmm ok", quoting(("payment_not_made", "hmm ok")))
    job = await job_of(shop, message_id)
    assert job.receipt is not None and job.receipt["changed"] == ["payment_check"]
    assert (await shown(shop, message_id)).explanation.ai == explanation.ASKED_FOR_CARE


@pytest.mark.asyncio
async def test_after_a_new_yes_nobody_reads_that_contact_has_ended(shop: Shop) -> None:  # noqa: F811
    case_id = await shop.failed_case()
    message_id = (await say(shop, "STOP", 3)).message_id
    before = await shown(shop, message_id)
    assert (before.contact, before.explanation.acknowledgement) == ("ended", explanation.NO_MORE)
    async with shop.sessions.begin() as session:
        await record_operator_answer(
            session,
            recovery_case_id=case_id,
            granted=True,
            channel=RecoveryChannel.SMS,
            operator_id="asha",
            reason="The customer called and wants the link",
            recorded_at=at(4),
            key=KEY,
        )
    after = await shown(shop, message_id)
    assert after.contact == "goes_on"
    assert after.explanation.done == (explanation.STOP_UNTIL_A_NEW_YES,)
    assert after.explanation.acknowledgement == explanation.THANKS
    assert "ended" not in after.explanation.next_step
