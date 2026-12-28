"""Diagnoses and downtimes in the shadow, against PostgreSQL.

Razorpay is a made-up transport and the model's answer was written by hand. Neither is evidence
about Razorpay or about a model.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models.intelligence import (
    DowntimeReadProgress,
    FailureDiagnosis,
    ProviderDowntimeNotice,
    ProviderDowntimeRecord,
    ShadowJob,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_promise import AIPartModeRecord
from app.db.models.purchase import Purchase
from app.db.models.webhook import WebhookEvent
from app.domain.customer_messages.ai_modes import AIPart
from app.domain.incidents.downtime import (
    DowntimeSeverity,
    DowntimeState,
    DowntimeStatus,
    NoticeEffect,
    NoticeOrigin,
    ProviderDowntime,
)
from app.domain.incidents.fusion import OutageBasis
from app.domain.payments.diagnosis import FailureCause
from app.domain.payments.sequence import Answer, AnswerReason
from app.integrations.sequence_diagnosis_task import (
    ReadingOutcome,
    RecordedSequenceAnswers,
    SequenceReader,
)
from app.services import payment_intelligence, shadow_diagnosis, shadow_parts
from app.services.payment_intelligence import (
    RECORDING,
    DiagnosisEvidence,
    DiagnosisSweep,
    count_outages,
    diagnose_and_store,
    load_diagnosis_evidence,
    load_outages,
    reader_of,
    reconcile_downtimes,
)
from app.services.payment_webhook_processor import (
    PaymentWebhookDisposition,
    process_canonical_payment_webhook,
)
from app.services.provider_downtime_service import MOST_ASKS, READ_EVERY, DowntimeReadOutcome
from app.services.provider_downtime_store import (
    SqlDowntimeStore,
    latest_state,
    load_downtimes,
    store_notice,
)
from app.services.shadow_parts import run_shadow_jobs
from tests.test_payment_diagnosis_integration import NETBANKING, ask_razorpay
from tests.test_purchase_recovery_integration import Shop, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_sequence_diagnosis_task import GOOD, StandIn

TEST_MODE = NoticeOrigin.PROVIDER_TEST_MODE
# The two parts that follow an event. The one of each hour has its own tests.
JOINED = shadow_parts.ShadowParts(
    after_failed_payment=shadow_diagnosis.after_failed_payment,
    after_downtime_event=shadow_diagnosis.after_downtime_event,
)
HOURLY = ShadowJob.part == "diagnosis_every_hour"


def settings(shop: Shop, **changes: Any) -> Settings:
    """Copied, not validated: the reads of the list may not be switched on in the product."""
    usual = Settings(
        _env_file=None,
        razorpay_key_id=SecretStr("rzp_test_key"),
        razorpay_key_secret=SecretStr("test-secret"),
        razorpay_account_id=shop.account_id,
    )
    return usual.model_copy(update=changes)


@pytest_asyncio.fixture
async def ours(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Shop]:
    monkeypatch.setattr(payment_intelligence, "get_settings", lambda: settings(shop))
    monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(0))
    monkeypatch.setattr(shadow_parts, "PARTS", JOINED)
    yield shop
    async with shop.sessions.begin() as session:
        records = select(ProviderDowntimeRecord.id).where(
            ProviderDowntimeRecord.account_id == shop.account_id
        )
        events = select(WebhookEvent.id).where(WebhookEvent.account_id == shop.account_id)
        for statement in (
            delete(ProviderDowntimeNotice).where(
                ProviderDowntimeNotice.provider_downtime_id.in_(records)
            ),
            delete(ProviderDowntimeRecord).where(
                ProviderDowntimeRecord.account_id == shop.account_id
            ),
            delete(DowntimeReadProgress).where(DowntimeReadProgress.account_id == shop.account_id),
            delete(ShadowJob).where(ShadowJob.subject_id.in_(events)),
            delete(ShadowJob).where(HOURLY),
        ):
            await session.execute(statement)


def seconds(minute: float) -> int:
    return int(at(minute).timestamp())


def entity(status: str = "started", minute: float = -10, **changes: Any) -> dict[str, Any]:
    return {
        "id": "down_Hdfc1",
        "entity": "payment.downtime",
        "method": "netbanking",
        "begin": seconds(-10),
        "end": None,
        "status": status,
        "scheduled": False,
        "severity": "high",
        "instrument": {"bank": "HDFC"},
        "created_at": seconds(-10),
        "updated_at": seconds(minute),
    } | changes


async def send(
    shop: Shop, status: str = "started", minute: float = -10, *, event: Any = None, **changes: Any
) -> tuple[UUID, PaymentWebhookDisposition]:
    """One signed event after its intake, through the real processing of events."""
    event_id = uuid4()
    body = event if event is not None else entity(status, minute, **changes)
    async with shop.sessions.begin() as session:
        session.add(
            WebhookEvent(
                id=event_id,
                provider="razorpay",
                provider_event_id=f"evt_{event_id.hex}",
                event_type=f"payment.downtime.{status}",
                account_id=shop.account_id,
                provider_created_at=at(minute),
                payload={
                    "entity": "event",
                    "account_id": shop.account_id,
                    "event": f"payment.downtime.{status}",
                    "contains": ["payment.downtime"],
                    "payload": {"payment.downtime": {"entity": body}},
                    "created_at": seconds(minute),
                },
                payload_sha256=uuid4().hex * 2,
                processing_status="received",
                delivery_count=1,
                first_received_at=at(minute),
                last_received_at=at(minute),
            )
        )
    async with shop.sessions.begin() as session:
        result = await process_canonical_payment_webhook(session, event_id, processed_at=at(minute))
    return event_id, result.disposition


async def run_jobs(shop: Shop, minute: float = 60) -> int:
    return await run_shadow_jobs(shop.sessions, now=at(minute))


async def evidence(shop: Shop, minute: float = 60) -> DiagnosisEvidence:
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        found = await load_diagnosis_evidence(session, purchase_id=purchase.id, as_of=at(minute))
    assert found is not None
    return found


async def diagnoses(shop: Shop) -> int:
    purchase = await shop.purchase()
    return await count(shop, FailureDiagnosis, FailureDiagnosis.purchase_id == purchase.id)


async def numbers(shop: Shop) -> list[int]:
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(FailureDiagnosis.number)
                .where(FailureDiagnosis.purchase_id == purchase.id)
                .order_by(FailureDiagnosis.number)
            )
        )


async def count(shop: Shop, model: Any, *where: Any) -> int:
    async with shop.sessions() as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def downtimes(shop: Shop) -> list[ProviderDowntime]:
    async with shop.sessions() as session:
        return list(
            await load_downtimes(
                session, since=at(-10_000), until=at(10_000), account_id=shop.account_id
            )
        )


def always(reader: SequenceReader | None) -> payment_intelligence.ReaderForShop:
    """A model that explains at every shop. In the product the mode of the shop decides."""

    async def for_shop(session: AsyncSession, account_id: str) -> SequenceReader | None:
        return reader

    return for_shop


async def sweep(shop: Shop, minute: float = 60, reader: SequenceReader | None = None) -> int:
    """How many rows this purchase got in one round."""
    before = await diagnoses(shop)
    result = await DiagnosisSweep(shop.sessions, reader_for=always(reader)).run(now=at(minute))
    assert result.looked >= 1
    return await diagnoses(shop) - before


# --- Diagnoses. ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_failed_payment_gets_one_stored_and_readable_diagnosis(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0)
    assert await diagnoses(ours) == 0, "nothing is diagnosed inside the payment"
    assert await run_jobs(ours) == 1 and await run_jobs(ours) == 0

    found = await evidence(ours)
    assert found.current and found.answer is Answer.KNOWN_CAUSE and not found.simulated
    assert found.causes == (FailureCause.WRONG_DETAILS,)
    assert ("error_reason", "incorrect_pin") in {(fact.field, fact.value) for fact in found.facts}
    assert found.records[found.facts[0].evidence_id].startswith("evt_")
    assert found.hypotheses == (), "nobody was asked"
    assert (found.rules_version, found.table_version) == ("sequence-v1", "razorpay-2026-12-27")

    # Looking again adds nothing, also when two look at the same moment.
    assert await sweep(ours) == 0
    await asyncio.gather(sweep(ours, 61), sweep(ours, 61))
    assert await diagnoses(ours) == 1


@pytest.mark.asyncio
async def test_two_at_the_same_moment_store_one_row(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0)
    purchase = await ours.purchase()

    async def look() -> bool:
        async with ours.sessions.begin() as session:
            return await diagnose_and_store(
                session, purchase_id=purchase.id, as_of=at(60), reader_for=None
            )

    assert sorted(await asyncio.gather(*(look() for _ in range(4)))) == [False] * 3 + [True]


@pytest.mark.asyncio
async def test_a_later_answer_of_razorpay_leads_to_a_second_row(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0, extra={"error_reason": None})
    await run_jobs(ours)
    first = await evidence(ours, 5)
    assert first.answer is Answer.EVIDENCE_MISSING and first.causes == ()

    await ask_razorpay(ours, "a", "insufficient_funds")
    stale = await evidence(ours)
    assert not stale.current and stale.diagnosis_id == first.diagnosis_id
    assert await run_jobs(ours) == 1, "a second report has a job of its own"
    assert await sweep(ours) == 0
    second = await evidence(ours)
    assert second.current and second.causes == (FailureCause.INSUFFICIENT_FUNDS,)
    assert await diagnoses(ours) == 2, "the first answer stays readable"


@pytest.mark.asyncio
async def test_facts_that_change_back_get_a_new_row(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0)
    await run_jobs(ours)
    first = await evidence(ours)

    async def state(value: str) -> None:
        async with ours.sessions.begin() as session:
            await session.execute(
                update(PaymentAttempt)
                .where(PaymentAttempt.provider_payment_id == ours.payment_id("a"))
                .values(current_state=value, recovery_eligible=value == "failed")
            )

    await state("authorized")
    assert await sweep(ours, 61) == 1 and (await evidence(ours, 61)).diagnosis_id != (
        first.diagnosis_id
    )
    await state("failed")
    assert not (await evidence(ours, 62)).current, "an older row never speaks for now"
    assert await sweep(ours, 62) == 1
    third = await evidence(ours, 62)
    assert third.current and third.facts == first.facts
    assert third.diagnosis_id != first.diagnosis_id and await numbers(ours) == [1, 2, 3]


@pytest.mark.asyncio
async def test_the_order_of_payment_events_changes_nothing(ours: Shop) -> None:
    other = {"error_reason": "card_expired", "method": "card"}
    await ours.webhook("b", "failed", 10, extra=other)
    await ours.webhook("a", "failed", 0)
    await run_jobs(ours)
    found = await evidence(ours)
    assert found.about == "attempt-2" and found.causes == (FailureCause.INSTRUMENT_UNUSABLE,)


@pytest.mark.asyncio
async def test_an_unknown_cause_is_stored_as_unknown(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0, extra={"error_reason": "a_new_reason"})
    await ask_razorpay(ours, "a", "a_new_reason")
    await run_jobs(ours)
    await sweep(ours)
    found = await evidence(ours)
    assert found.answer is Answer.CANNOT_BE_KNOWN and found.causes == ()


@pytest.mark.asyncio
async def test_malformed_error_fields_are_no_cause_and_no_failure(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0)
    async with ours.sessions.begin() as session:
        event = await session.scalar(
            select(WebhookEvent).where(WebhookEvent.account_id == ours.account_id)
        )
        assert event is not None
        payload = json.loads(json.dumps(event.payload))
        payload["payload"]["payment"]["entity"] |= {"error_reason": {"x": 1}, "error_code": 7}
        event.payload = payload
    assert await run_jobs(ours) == 1
    assert (await evidence(ours)).causes == ()


@pytest.mark.asyncio
async def test_one_bad_purchase_never_holds_back_the_others(
    ours: Shop, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await ours.webhook("a", "failed", 0)
    good = (await ours.purchase()).id
    first, last = UUID(int=0), UUID(int=2**128 - 1)
    turns = DiagnosisSweep(ours.sessions, reader_for=None)

    async def next_ones(now: datetime) -> list[UUID]:
        return [first, good, last]

    monkeypatch.setattr(turns, "_next_ones", next_ones)
    result = await turns.run(now=at(60))
    assert (result.looked, result.stored, result.failed) == (3, 1, 2)
    assert "LookupError" in caplog.text and str(first) not in caplog.text


@pytest.mark.asyncio
async def test_every_purchase_gets_its_turn(ours: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(payment_intelligence, "PURCHASES_IN_A_ROUND", 1)
    orders = [ours.order_id, *(f"order_{n}{ours.order_id[-20:]}" for n in range(2))]
    for number, order_id in enumerate(orders):
        await ours.webhook(f"p{number}", "failed", number, order_id=order_id)
    turns = DiagnosisSweep(ours.sessions, reader_for=None)
    for _ in range(3):
        assert (await turns.run(now=at(60))).looked == 1
    ids = select(Purchase.id).where(Purchase.account_id == ours.account_id)
    assert await count(ours, FailureDiagnosis, FailureDiagnosis.purchase_id.in_(ids)) == 3
    assert (await turns.run(now=at(60))).stored == 0, "it begins again at the first one"
    late = DiagnosisSweep(ours.sessions, reader_for=None)
    assert (await late.run(now=at(0) + timedelta(days=9))).looked == 0


@pytest.mark.asyncio
async def test_a_diagnosis_that_cannot_be_stored_leaves_the_payment(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(payment_intelligence, "RULES_VERSION", "x" * 65)
    assert await ours.webhook("a", "failed", 0) is PaymentWebhookDisposition.PROJECTED
    assert await run_jobs(ours) == 0 and await diagnoses(ours) == 0
    attempt = await ours.attempt("a")
    assert attempt.current_state == "failed"
    async with ours.sessions() as session:
        job = await session.scalar(select(ShadowJob).where(ShadowJob.subject_id == attempt.id))
    assert job is not None and (job.tries, job.done_at) == (1, None) and job.last_error

    monkeypatch.setattr(payment_intelligence, "RULES_VERSION", "sequence-v1")
    assert await run_jobs(ours, 62) == 1 and await diagnoses(ours) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["before the row", "after the row"])
async def test_a_running_job_never_costs_a_payment(
    ours: Shop, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """Both work on the same attempt. The payment ends while the job is still open."""
    await ours.webhook("a", "failed", 0)
    reached, go_on = asyncio.Event(), asyncio.Event()
    real = payment_intelligence.diagnose_and_store

    async def held(*arguments: Any, **named: Any) -> bool:
        stored = where == "after the row" and await real(*arguments, **named)
        reached.set()
        await go_on.wait()
        return stored or await real(*arguments, **named)

    monkeypatch.setattr(payment_intelligence, "diagnose_and_store", held)
    job = asyncio.create_task(run_jobs(ours))
    await reached.wait()
    try:
        # The job goes on only after this. A payment that waited for it could never get here, and
        # one that waited half a second and gave up would have lost its note, see below.
        async with asyncio.timeout(10):
            assert await ours.webhook("a", "failed", 1) is PaymentWebhookDisposition.PROJECTED
            assert await ours.webhook("a", "captured", 2) is PaymentWebhookDisposition.PROJECTED
        assert not job.done()
        assert (await ours.attempt("a")).current_state == "captured"
    finally:
        go_on.set()
    assert await job == 1
    monkeypatch.setattr(payment_intelligence, "diagnose_and_store", real)
    assert await run_jobs(ours, 62) == 1, "the second report has its own job"
    await sweep(ours, 62)
    assert (await evidence(ours, 62)).current


@pytest.mark.asyncio
async def test_what_a_payment_holds_is_read_without_waiting(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0)
    event_id, _ = await send(ours)
    purchase = await ours.purchase()
    async with ours.sessions.begin() as session:
        for model, row_id in (
            (Purchase, purchase.id),
            (PaymentAttempt, (await ours.attempt("a")).id),
            (WebhookEvent, event_id),
        ):
            await session.execute(select(model).where(model.id == row_id).with_for_update())
        async with asyncio.timeout(2):
            assert await run_jobs(ours) == 2
            result = await DiagnosisSweep(ours.sessions, reader_for=None).run(now=at(60))
    assert result.failed == result.busy == 0
    assert await diagnoses(ours) == 1 and len(await downtimes(ours)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
async def test_a_payment_and_a_join_go_on_beside_an_open_look(ours: Shop, isolation: str) -> None:
    """The look has stored its rows and is still open, as in the hour and in the worker."""
    other = f"order_n{ours.order_id[-20:]}"
    await ours.webhook("a", "failed", 0)
    await ours.webhook("b", "failed", 0, order_id=other)
    event_id, _ = await send(ours)
    root = await ours.purchase()
    async with ours.sessions.begin() as look:
        await look.connection(execution_options={"isolation_level": isolation})
        result = await payment_intelligence.look_from(look, uuid4(), now=at(60), reader_for=None)
        await payment_intelligence.store_event(look, event_id, handled_at=at(60))
        assert result.stored >= 2
        async with asyncio.timeout(10):
            await ours.webhook("a", "failed", 1)
            await ours.webhook("a", "captured", 2)
            await ask_razorpay(ours, "b", "insufficient_funds")
            assert (await send(ours, "resolved", 20, end=seconds(19)))[1] is (
                PaymentWebhookDisposition.PROJECTED
            )
            async with ours.sessions.begin() as payment:
                await payment.execute(select(func.set_config("lock_timeout", "200", True)))
                both = await payment.scalars(
                    select(Purchase)
                    .where(Purchase.account_id == ours.account_id)
                    .order_by(Purchase.id)
                    .with_for_update()
                )
                for item in both:
                    if item.id != root.id:
                        item.joined_into_id = root.id
    assert (await ours.attempt("a")).current_state == "captured"


@pytest.mark.asyncio
async def test_a_slow_round_never_stores_what_it_knew_at_its_start(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round began at minute 5. Before it came to this purchase, a second payment failed."""
    await ours.webhook("a", "failed", 0)
    await ours.webhook("b", "failed", 6, extra={"method": "card", "error_reason": "card_expired"})
    purchase = await ours.purchase()

    async def look(clock: float) -> bool:
        monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(clock))
        async with ours.sessions.begin() as session:
            return await diagnose_and_store(
                session, purchase_id=purchase.id, as_of=at(5), reader_for=None
            )

    assert await look(7)
    # The usual case, and a second machine whose clock is behind.
    assert not await look(8) and not await look(5)
    found = await evidence(ours)
    assert found.current and found.about == "attempt-2" and await numbers(ours) == [1]


@pytest.mark.asyncio
async def test_evidence_is_fresh_also_in_an_old_session(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0)
    await run_jobs(ours)
    purchase = await ours.purchase()
    async with ours.sessions() as session:
        for expected in (True, False):
            found = await load_diagnosis_evidence(session, purchase_id=purchase.id, as_of=at(60))
            assert found is not None and found.current is expected
            await ours.webhook("a", "captured", 1)


@pytest.mark.asyncio
async def test_two_looks_at_joined_purchases_take_their_locks_in_one_order(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    order_ids = [ours.order_id, *(f"order_{n}{ours.order_id[-20:]}" for n in range(3))]
    for number, order_id in enumerate(order_ids):
        await ours.webhook(f"p{number}", "failed", number, order_id=order_id)
    async with ours.sessions.begin() as session:
        rows = list(
            await session.scalars(
                select(Purchase).where(Purchase.account_id == ours.account_id).order_by(Purchase.id)
            )
        )
        rows[0].joined_into_id = rows[3].id
        roots = [item.id for item in rows[1:]]
    seen: list[UUID] = []

    async def note(_: Any, *, purchase_id: UUID, **__: Any) -> bool:
        seen.append(purchase_id)
        return False

    monkeypatch.setattr(payment_intelligence, "diagnose_and_store", note)
    async with ours.sessions.begin() as session:
        await payment_intelligence.look_from(session, rows[2].id, now=at(60), reader_for=None)
    assert [item for item in seen if item in roots] == roots and rows[0].id not in seen


@pytest.mark.asyncio
async def test_a_look_that_was_overtaken_starts_again(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow look read its facts before a payment changed them. A fast one stores in between."""
    await ours.webhook("a", "failed", 0)
    purchase = await ours.purchase()
    real, reached, go_on = (
        payment_intelligence.diagnose_with_reader,
        asyncio.Event(),
        asyncio.Event(),
    )
    calls = 0

    async def slow_at_first(*arguments: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            reached.set()
            await go_on.wait()
        return await real(*arguments)

    monkeypatch.setattr(payment_intelligence, "diagnose_with_reader", slow_at_first)

    async def look() -> bool:
        async with ours.sessions.begin() as session:
            return await diagnose_and_store(
                session, purchase_id=purchase.id, as_of=at(60), reader_for=None
            )

    slow = asyncio.create_task(look())
    await reached.wait()
    await ask_razorpay(ours, "a", "insufficient_funds")
    assert await look()
    go_on.set()
    assert not await slow, "it looked again and found nothing new"
    found = await evidence(ours)
    assert found.current and FailureCause.INSUFFICIENT_FUNDS in found.causes
    assert await numbers(ours) == [1]


@pytest.mark.asyncio
async def test_a_row_that_is_wrong_is_a_fault_and_no_race(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ours.webhook("a", "failed", 0)
    columns = payment_intelligence._columns

    def wrong(found: Any) -> dict[str, object]:
        return columns(found) | {"causes": []}

    monkeypatch.setattr(payment_intelligence, "_columns", wrong)
    result = await DiagnosisSweep(ours.sessions, reader_for=None).run(now=at(60))
    assert result.failed >= 1 and result.busy == 0 and await diagnoses(ours) == 0


@pytest.mark.asyncio
async def test_a_late_job_says_what_is_known_now(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ours.webhook("a", "failed", 0, extra={"error_reason": None})
    await ask_razorpay(ours, "a", "insufficient_funds")
    monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(26))
    await run_jobs(ours)
    found = await evidence(ours)
    assert (found.as_of, found.causes) == (at(26), (FailureCause.INSUFFICIENT_FUNDS,))


@pytest.mark.asyncio
async def test_an_older_answer_is_found_after_a_join(ours: Shop) -> None:
    other = f"order_n{ours.order_id[-20:]}"
    await ours.webhook("a", "failed", 0, order_id=other)
    await run_jobs(ours)
    await ours.webhook("b", "failed", 5)
    root = await ours.purchase()
    async with ours.sessions.begin() as session:
        joined = await session.scalar(
            select(Purchase).where(Purchase.account_id == ours.account_id, Purchase.id != root.id)
        )
        assert joined is not None
        joined.joined_into_id = root.id
    found = await evidence(ours)
    assert found.purchase_id == joined.id and not found.current


@pytest.mark.asyncio
async def test_a_record_of_another_shop_is_never_diagnosed(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0)
    async with ours.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == ours.payment_id("a"))
            .values(account_id="acc_other")
        )
    assert await run_jobs(ours) == 0 and await diagnoses(ours) == 0


@pytest.mark.asyncio
async def test_without_a_shop_nothing_is_stored_and_nothing_fails(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0)
    purchase = await ours.purchase()
    async with ours.sessions.begin() as session:
        for model in (Purchase, PaymentAttempt):
            await session.execute(
                update(model).where(model.account_id == ours.account_id).values(account_id=None)
            )
    try:
        assert await run_jobs(ours) == 1
        assert await count(ours, FailureDiagnosis, FailureDiagnosis.purchase_id == purchase.id) == 0
    finally:
        async with ours.sessions.begin() as session:
            await session.execute(
                update(Purchase)
                .where(Purchase.id == purchase.id)
                .values(account_id=ours.account_id)
            )
            await session.execute(
                update(PaymentAttempt)
                .where(PaymentAttempt.purchase_id == purchase.id)
                .values(account_id=ours.account_id)
            )
    event_id, _ = await send(ours)
    async with ours.sessions.begin() as session:
        event = await session.get_one(WebhookEvent, event_id)
        event.payload = event.payload | {"account_id": None}
    assert await run_jobs(ours) == 1 and await downtimes(ours) == []


# --- The switch, and the look of each hour. -------------------------------------------------------


def turn(shop: Shop, monkeypatch: pytest.MonkeyPatch, *, on: bool) -> None:
    monkeypatch.setattr(shadow_parts, "PARTS", None)
    monkeypatch.setattr(
        shadow_parts, "get_settings", lambda: settings(shop, shadow_diagnosis_enabled=on)
    )


@pytest.mark.asyncio
async def test_the_switch_joins_all_three_and_is_off_at_first(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not settings(ours).shadow_diagnosis_enabled
    turn(ours, monkeypatch, on=False)
    await ours.webhook("a", "failed", 0)
    assert await run_jobs(ours) == 0 and await diagnoses(ours) == 0

    turn(ours, monkeypatch, on=True)
    joined = shadow_parts.parts()
    assert joined == shadow_parts.ShadowParts(
        after_failed_payment=shadow_diagnosis.after_failed_payment,
        after_downtime_event=shadow_diagnosis.after_downtime_event,
        diagnosis_every_hour=shadow_diagnosis.diagnosis_every_hour,
    )
    # The failure from before the switch had no note. The look of the hour finds it, once.
    assert await run_jobs(ours) == 1 and await diagnoses(ours) == 1
    assert await run_jobs(ours, 61) == 0, "once in an hour"
    assert await run_jobs(ours, 121) == 1 and await diagnoses(ours) == 1


@pytest.mark.asyncio
async def test_the_look_of_an_hour_keeps_the_good_ones(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn(ours, monkeypatch, on=True)
    await ours.webhook("a", "failed", 0)
    good, attempt = (await ours.purchase()).id, await ours.attempt("a")
    ids = [UUID(int=0), good]

    async def chosen(*_: Any, after: UUID | None = None, **__: Any) -> list[UUID]:
        return ids if after is not None else []

    monkeypatch.setattr(payment_intelligence, "_recently_failed", chosen)
    async with ours.sessions.begin() as session:
        await session.execute(delete(ShadowJob).where(ShadowJob.subject_id == attempt.id))
    assert await run_jobs(ours) == 1 and await diagnoses(ours) == 1
    ids.remove(good)
    assert await run_jobs(ours, 121) == 0
    async with ours.sessions() as session:
        (error,) = await session.scalars(
            select(ShadowJob.last_error).where(HOURLY, ShadowJob.done_at.is_(None))
        )
    assert error == "RuntimeError", "when all fail, a person can see it"


# --- What a model says stands apart. --------------------------------------------------------------


async def open_question(shop: Shop) -> None:
    """The purchase for which ``stand-in-answers.jsonl`` holds an answer."""
    card = {"method": "card"}
    await shop.webhook("a", "failed", 0, extra=card | {"error_reason": "incorrect_otp"})
    await shop.webhook("b", "failed", 10, extra=card | {"error_reason": "authentication_failed"})


async def switch_explanations(shop: Shop, mode: str) -> None:
    """Off without a choice for the shop (contracts, section 43)."""
    reader = reader_of(settings(shop, payment_diagnosis_model="recorded"))
    assert reader is not None
    async with shop.sessions.begin() as session:
        session.add(
            AIPartModeRecord(
                account_id=shop.account_id,
                part=AIPart.FAILURE_EXPLANATION.value,
                mode=mode,
                reader_version=shadow_diagnosis.version_of(reader),
                changed_at=at(0),
                changed_by="a test",
                reason="a test",
                version=1,
            )
        )


@pytest.mark.asyncio
async def test_a_recorded_answer_is_stored_beside_the_rules(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = settings(ours, payment_diagnosis_model="recorded")
    monkeypatch.setattr(payment_intelligence, "get_settings", lambda: recorded)
    monkeypatch.setattr(shadow_diagnosis, "get_settings", lambda: recorded)
    await switch_explanations(ours, "recorded")
    await open_question(ours)
    await run_jobs(ours)
    found = await evidence(ours)
    assert found.answer is Answer.HYPOTHESIS and len(found.causes) > 1
    (guess,) = found.hypotheses
    assert guess.outcome is ReadingOutcome.CITATIONS_EXIST and guess.cause in found.causes
    assert (guess.provider, guess.model) == ("recorded", "written_by_hand")
    assert guess.sentence and guess.citations and guess.sentence not in repr(found.facts)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "outcome", "problem"),
    [
        (StandIn(error=RuntimeError("down")), "failed", "RuntimeError"),
        (StandIn("not json"), "discarded", "malformed_response"),
        (StandIn(GOOD | {"citations": []}), "discarded", "no_citation"),
        (StandIn(GOOD | {"cause": "risk_check"}), "discarded", "cause_not_open"),
    ],
)
async def test_without_a_usable_answer_the_rules_stand(
    ours: Shop, model: StandIn, outcome: str, problem: str
) -> None:
    await open_question(ours)
    assert await sweep(ours, reader=SequenceReader(model)) == 1
    found = await evidence(ours)
    assert found.answer is Answer.HYPOTHESIS and len(found.causes) > 1
    (guess,) = found.hypotheses
    assert (guess.outcome.value, guess.problem) == (outcome, problem)
    assert guess.cause is None and guess.sentence is None


@pytest.mark.asyncio
async def test_an_answer_that_cannot_be_stored_never_takes_the_diagnosis_with_it(
    ours: Shop,
) -> None:
    class Nameless(StandIn):
        model_name = "m" * 200

    await open_question(ours)
    assert await sweep(ours, reader=SequenceReader(Nameless())) == 1
    assert (await evidence(ours)).hypotheses == ()


def test_a_broken_recording_leaves_the_rules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded: Any = SimpleNamespace(payment_diagnosis_model="recorded")
    payment_intelligence._recorded_reader.cache_clear()
    for content in (None, "", "{}", "[1]", "no json"):
        path = tmp_path / "answers.jsonl"
        if content is not None:
            path.write_text(content)
        monkeypatch.setattr(payment_intelligence, "RECORDING", path)
        assert reader_of(recorded) is None
    monkeypatch.undo()
    assert reader_of(recorded) is not None
    assert RecordedSequenceAnswers(RECORDING).model_name == "written_by_hand"
    assert reader_of(SimpleNamespace(payment_diagnosis_model="off")) is None  # type: ignore[arg-type]


# --- Downtime events. -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_event_becomes_a_record_and_the_same_event_counts_once(ours: Shop) -> None:
    event_id, disposition = await send(ours)
    assert disposition is PaymentWebhookDisposition.PROJECTED
    assert await downtimes(ours) == [], "nothing runs inside the transaction of the event"
    assert sum(await asyncio.gather(run_jobs(ours), run_jobs(ours))) == 1
    (record,) = await downtimes(ours)
    assert (record.origin, record.instrument.bank) == (TEST_MODE, "hdfc")
    assert record.severity is DowntimeSeverity.HIGH and record.begins_at == at(-10)

    async with ours.sessions.begin() as session:
        await payment_intelligence.store_event(session, event_id, handled_at=at(1))
    here = ProviderDowntimeNotice.webhook_event_id == event_id
    assert await count(ours, ProviderDowntimeNotice, here) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("order", list(permutations(range(3))))
async def test_events_in_every_order_give_the_same_record(
    ours: Shop, order: tuple[int, ...]
) -> None:
    events: list[tuple[str, float, dict[str, Any]]] = [
        ("started", -10, {}),
        ("updated", 5, {"severity": "low"}),
        ("resolved", 20, {"end": seconds(19), "severity": "low"}),
    ]
    for number in (*order, order[0]):
        status, minute, changes = events[number]
        await send(ours, status, minute, **changes)
        await run_jobs(ours)
    (record,) = await downtimes(ours)
    assert record.status is DowntimeStatus.RESOLVED and record.ends_at == at(19)
    assert record.severity_at(at(0)) is DowntimeSeverity.HIGH
    assert record.severity_at(at(10)) is DowntimeSeverity.LOW
    assert record.covers(at(10)) and not record.covers(at(25))
    async with ours.sessions() as session:
        effects = (
            await session.scalars(
                select(ProviderDowntimeNotice.effect).where(
                    ProviderDowntimeNotice.webhook_event_id.in_(
                        select(WebhookEvent.id).where(WebhookEvent.account_id == ours.account_id)
                    )
                )
            )
        ).all()
    assert len(effects) == 4 and effects.count("new") == 1 and effects.count("ignored") == 1


@pytest.mark.asyncio
async def test_two_events_at_the_same_moment_are_both_kept(ours: Shop) -> None:
    await send(ours)
    await send(ours, "resolved", 20, end=seconds(19))
    async with ours.sessions() as session:
        ids = (
            await session.scalars(
                select(WebhookEvent.id).where(WebhookEvent.account_id == ours.account_id)
            )
        ).all()

    async def handle(event_id: UUID) -> None:
        async with ours.sessions.begin() as session:
            await payment_intelligence.store_event(session, event_id, handled_at=at(21))

    await asyncio.gather(*(handle(event_id) for event_id in ids))
    (record,) = await downtimes(ours)
    assert record.status is DowntimeStatus.RESOLVED and record.ends_at == at(19)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "event", [{}, [], entity(id="secret text"), entity(severity="terrible"), entity(begin="now")]
)
async def test_a_malformed_event_stays_visible_and_is_not_tried_for_ever(
    ours: Shop, event: Any, caplog: pytest.LogCaptureFixture
) -> None:
    event_id, _ = await send(ours, event=event)
    for day in range(8):
        await run_jobs(ours, 60 + day * 24 * 60)
    assert await downtimes(ours) == []
    async with ours.sessions() as session:
        job = await session.scalar(select(ShadowJob).where(ShadowJob.subject_id == event_id))
    assert job is not None and job.done_at is None and job.tries == 5
    assert job.last_error == "DowntimeUnreadableError"
    assert "secret text" not in caplog.text and "terrible" not in caplog.text


@pytest.mark.asyncio
async def test_the_origin_never_comes_from_the_event(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    def key(value: str | None) -> Settings:
        return settings(ours, razorpay_key_id=SecretStr(value) if value else None)

    monkeypatch.setattr(payment_intelligence, "get_settings", lambda: key(None))
    await send(ours, origin="provider_live")
    assert await run_jobs(ours) == 0 and await downtimes(ours) == [], "without a key: unknown"
    monkeypatch.setattr(payment_intelligence, "get_settings", lambda: key("rzp_live_key"))
    await run_jobs(ours, 62)
    assert [item.origin for item in await downtimes(ours)] == [NoticeOrigin.PROVIDER_LIVE]

    event_id, _ = await send(ours, id="down_Replay")
    async with ours.sessions.begin() as session:
        event = await session.get_one(WebhookEvent, event_id)
        event.payload = event.payload | {"reclaimrail_evidence_source": "controlled_synthetic"}
    await run_jobs(ours, 62)
    origins = {item.downtime_id: item.origin for item in await downtimes(ours)}
    assert origins["down_Replay"] is NoticeOrigin.REPLAY


@pytest.mark.asyncio
async def test_a_notice_after_the_failure_reaches_the_diagnosis(ours: Shop) -> None:
    await ours.webhook("a", "failed", 0, extra=NETBANKING)
    await ask_razorpay(ours, "a", "payment_failed")
    await run_jobs(ours)
    await sweep(ours, 20)
    assert (await evidence(ours, 20)).answer is Answer.CANNOT_BE_KNOWN

    # Told late, but it began before the payment.
    await send(ours, "started", 25)
    await run_jobs(ours)
    assert await sweep(ours, 30) == 1
    found = await evidence(ours, 30)
    assert found.answer is Answer.HYPOTHESIS and found.reason is AnswerReason.OUTAGE_AT_THAT_TIME
    assert found.causes == (FailureCause.BANK_OR_APP_DOWN,)
    assert any(name.startswith("downtime:down_Hdfc1") for name in found.records.values())
    # Its end changes nothing about the moment of the payment.
    await send(ours, "resolved", 40, end=seconds(39))
    await run_jobs(ours)
    await sweep(ours, 45)
    assert (await evidence(ours, 45)).answer is Answer.HYPOTHESIS


# --- Lost events: Razorpay's list, with a made-up transport. --------------------------------------


class Razorpay:
    def __init__(self, *listed: dict[str, Any], by_id: dict[str, Any] | None = None) -> None:
        self.listed, self.by_id, self.calls = list(listed), by_id or {}, list[str]()
        self.silent = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        self.calls.append(name)
        if self.silent:
            return httpx2.Response(503)
        if name == "downtimes":
            items = [dict(item) for item in self.listed]
            return httpx2.Response(200, json={"entity": "collection", "items": items})
        if name in self.by_id:
            return httpx2.Response(200, json=self.by_id[name])
        return httpx2.Response(
            400, json={"error": {"description": "The id provided does not exist."}}
        )


async def read(shop: Shop, razorpay: Razorpay, minute: float) -> Any:
    return await reconcile_downtimes(
        shop.sessions,
        settings(shop, downtime_reads_enabled=True),
        now=at(minute),
        transport=httpx2.MockTransport(razorpay),
    )


@pytest.mark.asyncio
async def test_a_lost_end_is_found_by_reading(ours: Shop) -> None:
    await send(ours)
    await run_jobs(ours)
    razorpay = Razorpay(by_id={"down_Hdfc1": entity("resolved", 30, end=seconds(29))})
    report = await read(ours, razorpay, 35)
    assert report.ends_recovered == ("down_Hdfc1",)
    (record,) = await downtimes(ours)
    assert record.ends_at == at(29) and record.state_at(at(35)) is DowntimeState.ENDED
    # The lost event comes after all. It adds a note and no second record.
    await send(ours, "resolved", 30, end=seconds(29))
    await run_jobs(ours)
    assert len(await downtimes(ours)) == 1


@pytest.mark.asyncio
async def test_reads_are_off_and_then_nothing_is_asked(ours: Shop) -> None:
    razorpay = Razorpay()
    for changes in (
        {},
        {"downtime_reads_enabled": True, "razorpay_account_id": None},
        {"downtime_reads_enabled": True, "razorpay_key_id": SecretStr("rzp_live_key")},
    ):
        assert (
            await reconcile_downtimes(
                ours.sessions,
                settings(ours, **changes),
                now=at(0),
                transport=httpx2.MockTransport(razorpay),
            )
            is None
        )
    assert razorpay.calls == []


@pytest.mark.asyncio
async def test_two_workers_and_a_restart_never_read_faster(ours: Shop) -> None:
    razorpay = Razorpay(entity())
    reports = await asyncio.gather(*(read(ours, razorpay, 0) for _ in range(3)))
    assert sorted(item.outcome.value for item in reports) == ["not_due", "not_due", "read"]
    assert razorpay.calls == ["downtimes"] and len(await downtimes(ours)) == 1

    # A worker that stops in the middle has taken its turn all the same.
    store = SqlDowntimeStore(ours.sessions, account_id=ours.account_id, origin=TEST_MODE, now=at(5))
    assert (await store.read_state()).next_read_at == at(5)
    assert (await read(ours, razorpay, 6)).outcome is DowntimeReadOutcome.NOT_DUE
    assert (await read(ours, razorpay, 10)).outcome is DowntimeReadOutcome.READ


@pytest.mark.asyncio
async def test_the_pace_and_the_limit_are_stored(ours: Shop) -> None:
    await send(ours)
    await run_jobs(ours)
    razorpay = Razorpay(by_id={"down_Hdfc1": entity()})
    minute = 0.0
    while minute < 24 * 60:
        report = await read(ours, razorpay, minute)
        minute += READ_EVERY.total_seconds() / 60
    assert razorpay.calls.count("down_Hdfc1") == MOST_ASKS
    assert report.needs_person and report.given_up == ("down_Hdfc1",)
    (record,) = await downtimes(ours)
    assert not record.ended and record.state_at(at(minute)) is DowntimeState.UNCONFIRMED

    razorpay.silent = True
    for _ in range(3):
        async with ours.sessions() as session:
            state = await latest_state(session, account_id=ours.account_id, origin=TEST_MODE)
        assert state is not None and state.next_read_at is not None
        minute = (state.next_read_at - at(0)).total_seconds() / 60
        await read(ours, razorpay, minute)
    async with ours.sessions() as session:
        state = await latest_state(session, account_id=ours.account_id, origin=TEST_MODE)
        nobody = await latest_state(session, account_id="acc_nobody", origin=TEST_MODE)
    assert state is not None and state.failures_in_a_row == 3 and state.needs_person
    assert state.next_read_at == at(minute + 20) and nobody is None


@pytest.mark.asyncio
async def test_an_unknown_id_ends_it_and_a_new_word_brings_it_back(ours: Shop) -> None:
    await send(ours)
    await run_jobs(ours)
    assert (await read(ours, Razorpay(), 5)).gone == ("down_Hdfc1",)
    (record,) = await downtimes(ours)
    assert record.ended and record.ends_at is None and record.gone_at == at(5)
    await send(ours, "updated", 20)
    await run_jobs(ours)
    (record,) = await downtimes(ours)
    assert not record.ended and record.status is DowntimeStatus.UPDATED


@pytest.mark.asyncio
async def test_a_database_that_fails_in_the_middle_changes_no_record(
    ours: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await send(ours)
    await run_jobs(ours)
    before = await downtimes(ours)

    async def broken(*_: object, **__: object) -> None:
        raise ConnectionError("the database is gone")

    asked = SqlDowntimeStore.asked
    monkeypatch.setattr(SqlDowntimeStore, "asked", broken)
    razorpay = Razorpay(by_id={"down_Hdfc1": entity("resolved", 30, end=seconds(29))})
    with pytest.raises(ConnectionError):
        await read(ours, razorpay, 35)
    assert await downtimes(ours) == before
    monkeypatch.setattr(SqlDowntimeStore, "asked", asked)
    assert (await read(ours, razorpay, 36)).outcome is DowntimeReadOutcome.NOT_DUE
    assert (await read(ours, razorpay, 40)).ends_recovered == ("down_Hdfc1",)


@pytest.mark.asyncio
async def test_a_notice_of_no_shop_or_another_shop_is_refused(ours: Shop) -> None:
    await send(ours)
    await run_jobs(ours)
    (record,) = await downtimes(ours)
    store = SqlDowntimeStore(ours.sessions, account_id="acc_x", origin=TEST_MODE, now=at(0))
    with pytest.raises(ValueError, match="another shop"):
        await store.apply(record)
    async with ours.sessions() as session:
        with pytest.raises(ValueError, match="names none"):
            await store_notice(session, replace(record, account_id=None))
        assert (await store_notice(session, record))[1] is NoticeEffect.IGNORED


# --- Together with our own detector. --------------------------------------------------------------


@pytest.mark.asyncio
async def test_stored_notices_are_compared_with_our_own_detector(ours: Shop) -> None:
    await send(ours, "started", -10)
    await run_jobs(ours)
    async with ours.sessions() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        (now,) = await load_outages(session, now=at(0), account_id=ours.account_id)
        later = await load_outages(session, now=at(30), account_id=ours.account_id)
    assert now.basis is OutageBasis.PROVIDER_NOTICE and now.own_severity is None
    assert later == (), "nobody confirmed it for 15 minutes"
    assert (await count_outages(ours.sessions, now=at(0)))["outages_provider_notice"] >= 1
