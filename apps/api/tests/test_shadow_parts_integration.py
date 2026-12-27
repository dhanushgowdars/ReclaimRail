"""Where diagnosis, outages, control group and learning plug in (contracts, section 37).

The parts themselves are built elsewhere. Here stand-ins show what the product keeps, what the
database refuses, and that a part can never change a payment or a decision.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from time import monotonic
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.intelligence import (
    ExperimentAssignment,
    FailureDiagnosis,
    FailureHypothesis,
    LearningSetting,
    OptionBelief,
    ProviderDowntimeNotice,
    ProviderDowntimeRecord,
    PurchaseOutcome,
    ShadowJob,
    StrategyChoice,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryAction
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.webhook import WebhookEvent
from app.services import shadow_parts
from app.services.payment_webhook_processor import (
    PaymentWebhookDisposition,
    process_canonical_payment_webhook,
)
from app.services.recovery_outcome_batch import (
    discover_reconcilable_recovery_action_ids,
    run_recovery_outcome_batch,
)
from app.services.shadow_parts import ShadowParts, run_shadow_jobs
from tests.test_purchase_recovery_integration import FakePaymentLinks, Shop, at, run_intake
from tests.test_purchase_recovery_integration import shop as shop

DIGEST = "a" * 64


def diagnosis(purchase_id: UUID, **changes: Any) -> FailureDiagnosis:
    return FailureDiagnosis(
        **{
            "purchase_id": purchase_id,
            "number": 1,
            "as_of": at(1),
            "rules_version": "sequence-v1",
            "table_version": "razorpay-2026-12-25",
            "facts_sha256": DIGEST,
            "answer": "known_cause",
            "reason": "one_documented_cause",
            "causes": ["wrong_details"],
            "about": "attempt_1",
            "cited_facts": [{"evidence_id": "e1", "field": "error_reason", "value": "x"}],
            "gaps": [],
            "records": {"attempt_1": "evt_1"},
            "simulated": True,
            "diagnosed_at": at(1),
        }
        | changes
    )


def downtime(shop: Shop, **changes: Any) -> ProviderDowntimeRecord:
    return ProviderDowntimeRecord(
        **{
            "provider": "razorpay",
            "account_id": shop.account_id,
            "origin": "provider_test_mode",
            "downtime_id": "down_1",
            "method": "upi",
            "instrument": {"psp": "google_pay"},
            "unknown_fields": [],
            "status": "started",
            "severity": "high",
            "severities": [[at(10).isoformat(), "high"]],
            "scheduled": False,
            "begins_at": at(9),
            "updated_at": at(10),
            "confirmed_at": at(10),
        }
        | changes
    )


def assignment(purchase_id: UUID, **changes: Any) -> ExperimentAssignment:
    return ExperimentAssignment(
        **{
            "purchase_id": purchase_id,
            "account_id": "acc_shop",
            "generation": 1,
            "arm": "contacted",
            "control_ppm": 100_000,
            "draw": 100_000,
            "price_minor": 500,
            "currency": "INR",
            "assigned_at": at(1),
        }
        | changes
    )


async def refused(shop: Shop, *rows: Any) -> bool:
    try:
        async with shop.sessions.begin() as session:
            session.add_all(rows)
    except DBAPIError:
        return True
    return False


async def stored(shop: Shop, model: Any, *where: Any) -> int:
    async with shop.sessions() as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def downtime_event(shop: Shop) -> PaymentWebhookDisposition:
    event_id = uuid4()
    async with shop.sessions.begin() as session:
        session.add(
            WebhookEvent(
                id=event_id,
                provider="razorpay",
                provider_event_id=f"evt_{event_id.hex}",
                event_type="payment.downtime.started",
                account_id=shop.account_id,
                provider_created_at=at(10),
                payload={
                    "entity": "event",
                    "event": "payment.downtime.started",
                    "payload": {},
                    "created_at": int(at(10).timestamp()),
                },
                payload_sha256=DIGEST,
                processing_status="received",
                delivery_count=1,
                first_received_at=at(10),
                last_received_at=at(10),
            )
        )
    async with shop.sessions.begin() as session:
        result = await process_canonical_payment_webhook(session, event_id, processed_at=at(11))
        return result.disposition


# --- The places where a part plugs in. ----------------------------------------------------------


@pytest.mark.asyncio
async def test_without_parts_nothing_changes(shop: Shop) -> None:
    assert shadow_parts.PARTS is None and shadow_parts.parts() == ShadowParts()
    assert await downtime_event(shop) is PaymentWebhookDisposition.SKIPPED
    await shop.failed_case()
    attempt = await shop.attempt("a")
    assert await stored(shop, ShadowJob, ShadowJob.subject_id == attempt.id) == 0


async def run_jobs(shop: Shop, *, days: int = 0) -> int:
    return await run_shadow_jobs(shop.sessions, now=at(60) + timedelta(days=days))


@pytest.mark.asyncio
async def test_a_diagnosis_is_stored_once_after_the_failed_payment(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[UUID] = []

    async def diagnose(session: AsyncSession, attempt_id: UUID, now: datetime) -> None:
        asked.append(attempt_id)
        attempt = await session.get_one(PaymentAttempt, attempt_id)
        assert attempt.purchase_id is not None
        session.add(diagnosis(attempt.purchase_id, diagnosed_at=now))

    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_failed_payment=diagnose))
    await shop.webhook("a", "failed", 0)
    await shop.webhook("b", "captured", 1)
    assert asked == [], "nothing runs inside the transaction of the payment"
    # Two workers at the same moment.
    assert sum(await asyncio.gather(run_jobs(shop), run_jobs(shop))) == 1
    assert await run_jobs(shop) == 0
    attempt = await shop.attempt("a")
    assert asked == [attempt.id]
    assert (
        await stored(shop, FailureDiagnosis, FailureDiagnosis.purchase_id == attempt.purchase_id)
        == 1
    )


async def caught(session: AsyncSession, row_id: UUID) -> None:
    """The usual way to write "if it is not there yet". It ends the transaction of PostgreSQL."""
    with contextlib.suppress(DBAPIError):
        await session.execute(insert(OptionBelief).values(account_id="a", cause="c"))


async def change_a_payment(session: AsyncSession, row_id: UUID) -> None:
    for attempt in await session.scalars(select(PaymentAttempt)):
        attempt.error_reason = "payment_timed_out"


async def change_all_payments(session: AsyncSession, row_id: UUID) -> None:
    await session.execute(update(PaymentAttempt).values(error_reason="payment_timed_out"))


async def fail(session: AsyncSession, row_id: UUID) -> None:
    raise RuntimeError("a mistake in the part")


async def wrong_row(session: AsyncSession, row_id: UUID) -> None:
    session.add(diagnosis(row_id, answer="no_such_word"))


async def too_slow(session: AsyncSession, row_id: UUID) -> None:
    await session.execute(select(func.pg_sleep(30)))


async def ends_the_session(session: AsyncSession, row_id: UUID) -> None:
    await session.rollback()
    raise RuntimeError("after a rollback")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault",
    [
        fail,
        wrong_row,
        caught,
        change_a_payment,
        change_all_payments,
        too_slow,
        ends_the_session,
    ],
)
async def test_a_part_that_fails_leaves_payment_and_decision_as_they_are(
    shop: Shop,
    monkeypatch: pytest.MonkeyPatch,
    fault: Callable[[AsyncSession, UUID], Awaitable[None]],
) -> None:
    called: list[str] = []

    async def broken(session: AsyncSession, row_id: UUID, now: datetime) -> None:
        called.append(str(row_id))
        await fault(session, row_id)

    monkeypatch.setattr(shadow_parts, "SECONDS_FOR_A_PART", 1)
    monkeypatch.setattr(
        shadow_parts, "PARTS", ShadowParts(after_failed_payment=broken, after_decision=broken)
    )
    await shop.webhook("a", "failed", 0)
    before = await shop.attempt("a")
    assert before.current_state == "failed"
    await shop.allow_contact()
    await run_intake(shop, 30)
    assert await run_jobs(shop) == 0
    assert (await shop.attempt("a")).error_reason == before.error_reason != "payment_timed_out"
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        decisions = (
            await session.scalars(
                select(RecoveryDecisionRecord).where(
                    RecoveryDecisionRecord.purchase_id == purchase.id
                )
            )
        ).all()
        actions = await session.scalar(
            select(func.count())
            .select_from(RecoveryAction)
            .where(RecoveryAction.recovery_case_id == decisions[0].recovery_case_id)
        )
    assert decisions and actions
    subjects = {before.id, *(item.id for item in decisions)}
    # One failed payment and each new decision.
    assert set(called) == {str(subject) for subject in subjects}
    assert await stored(shop, FailureDiagnosis, FailureDiagnosis.purchase_id == purchase.id) == 0

    # It is tried again with growing pauses, five times in all, and then stays with its error.
    assert await run_jobs(shop) == 0
    assert len(called) == len(subjects), "not again at once"
    monkeypatch.setattr(shadow_parts, "SECONDS_FOR_A_PART", 0.2)
    for day in range(1, 7):
        await run_jobs(shop, days=day)
    async with shop.sessions() as session:
        jobs = (
            await session.scalars(select(ShadowJob).where(ShadowJob.subject_id.in_(subjects)))
        ).all()
    assert {(job.tries, job.done_at) for job in jobs} == {(5, None)}
    assert all(job.last_error for job in jobs) and len(called) == 5 * len(subjects)


@pytest.mark.asyncio
async def test_a_downtime_event_is_noted_and_read_by_a_part(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def read(session: AsyncSession, event_id: UUID, now: datetime) -> None:
        record = downtime(shop)
        session.add(record)
        await session.flush()
        session.add(
            ProviderDowntimeNotice(
                webhook_event_id=event_id,
                provider_downtime_id=record.id,
                effect="new",
                handled_at=now,
            )
        )

    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_downtime_event=read))
    ours = ProviderDowntimeRecord.account_id == shop.account_id
    try:
        assert await downtime_event(shop) is PaymentWebhookDisposition.PROJECTED
        assert await stored(shop, ProviderDowntimeRecord, ours) == 0
        assert await run_jobs(shop) == 1
        assert await stored(shop, ProviderDowntimeRecord, ours) == 1
    finally:
        async with shop.sessions.begin() as session:
            kept = select(ProviderDowntimeRecord.id).where(ours)
            await session.execute(
                delete(ProviderDowntimeNotice).where(
                    ProviderDowntimeNotice.provider_downtime_id.in_(kept)
                )
            )
            await session.execute(delete(ProviderDowntimeRecord).where(ours))


@pytest.mark.asyncio
async def test_the_part_of_the_hour_runs_once_in_an_hour(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    times: list[datetime] = []

    async def look(session: AsyncSession, hour: UUID, now: datetime) -> None:
        times.append(now)

    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(learning_every_hour=look))
    start = at(0).replace(minute=0, second=0, microsecond=0) + timedelta(days=4_000)
    try:
        for minute in (5, 6, 59, 61, 62):
            await run_shadow_jobs(shop.sessions, now=start + timedelta(minutes=minute))
        assert times == [start, start + timedelta(hours=1)]
    finally:
        async with shop.sessions.begin() as session:
            await session.execute(delete(ShadowJob).where(ShadowJob.part == "learning_every_hour"))


# --- Nothing here may hold up or lose a payment. ------------------------------------------------


@pytest.mark.asyncio
async def test_a_broken_or_held_job_table_never_costs_a_payment(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(session: AsyncSession, row_id: UUID, now: datetime) -> None: ...

    monkeypatch.setattr(
        shadow_parts, "PARTS", ShadowParts(after_failed_payment=nothing, after_decision=nothing)
    )
    # Somebody holds the whole table, as a migration would.
    async with shop.sessions.begin() as other:
        await other.execute(text("LOCK TABLE shadow_jobs IN ACCESS EXCLUSIVE MODE"))
        before = monotonic()
        await shop.webhook("held", "failed", 0)
        assert monotonic() - before < 5
    assert (await shop.attempt("held")).current_state == "failed"

    # An error of the database itself, also in the first question, ends only the savepoint.
    def fails(name: str) -> Any:
        return func.no_such_function(name)

    with monkeypatch.context() as patched:
        patched.setattr(shadow_parts.func, "current_setting", fails, raising=False)
        await shop.webhook("early", "failed", 0.5)
    assert (await shop.attempt("early")).current_state == "failed"

    # The table cannot be written at all.
    async def broken(*_: object) -> None:
        raise ProgrammingError("INSERT", None, Exception("no such table"))

    monkeypatch.setattr(shadow_parts, "_insert_note", broken)
    await shop.webhook("a", "failed", 1)
    await shop.allow_contact()
    await run_intake(shop, 30)
    assert (await shop.attempt("a")).current_state == "failed"
    purchase = await shop.purchase()
    decided = RecoveryDecisionRecord.purchase_id == purchase.id
    assert await stored(shop, RecoveryDecisionRecord, decided) >= 1
    assert await stored(shop, ShadowJob, ShadowJob.subject_id == (await shop.attempt("a")).id) == 0


@pytest.mark.asyncio
async def test_a_part_at_work_does_not_make_a_payment_wait(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    written, go_on = asyncio.Event(), asyncio.Event()

    async def slow(session: AsyncSession, attempt_id: UUID, now: datetime) -> None:
        attempt = await session.get_one(PaymentAttempt, attempt_id)
        assert attempt.purchase_id is not None
        session.add(diagnosis(attempt.purchase_id))
        await session.flush()
        written.set()
        await go_on.wait()

    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_failed_payment=slow))
    await shop.webhook("a", "failed", 0)
    work = asyncio.create_task(run_jobs(shop))
    await written.wait()
    # The part still holds its rows. The payment of the same purchase arrives.
    await asyncio.wait_for(shop.webhook("b", "captured", 5), timeout=3)
    assert (await shop.purchase()).status == "paid"
    assert not work.done()
    go_on.set()
    assert await work == 1


@pytest.mark.asyncio
async def test_a_second_report_about_one_attempt_is_looked_at_too(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[UUID] = []

    async def look(session: AsyncSession, attempt_id: UUID, now: datetime) -> None:
        seen.append(attempt_id)

    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_failed_payment=look))
    await shop.webhook("a", "failed", 0)
    await run_jobs(shop)
    async with shop.sessions.begin() as session:
        for _ in range(2):
            await shadow_parts.note_failed_payment(session, seen[0], at=at(7))
    assert await run_jobs(shop) == 1
    assert len(seen) == 2


async def core_update(session: AsyncSession, row_id: UUID) -> None:
    connection = await session.connection()
    await connection.execute(update(PaymentAttempt).values(error_reason="payment_timed_out"))


async def text_update(session: AsyncSession, row_id: UUID) -> None:
    await session.execute(text("UPDATE payment_attempts SET error_reason = 'payment_timed_out'"))


async def inside_a_select(session: AsyncSession, row_id: UUID) -> None:
    changed = (
        update(PaymentAttempt)
        .values(error_reason="payment_timed_out")
        .returning(PaymentAttempt.id)
        .cte("changed")
    )
    await session.execute(select(changed.c.id))


async def holds_a_payment(session: AsyncSession, row_id: UUID) -> None:
    await session.execute(select(PaymentAttempt.id).with_for_update())


async def refused_and_hidden(session: AsyncSession, row_id: UUID) -> None:
    with contextlib.suppress(PermissionError):
        await holds_a_payment(session, row_id)


async def commits(session: AsyncSession, row_id: UUID) -> None:
    await session.commit()


async def commits_below(session: AsyncSession, row_id: UUID) -> None:
    await (await session.connection()).commit()


async def text_inside(session: AsyncSession, row_id: UUID) -> None:
    await session.execute(select(text("pg_advisory_lock(1)")))


async def lifts_the_limit(session: AsyncSession, row_id: UUID) -> None:
    await session.execute(select(func.set_config("statement_timeout", "0", True)))


async def leaves(session: AsyncSession, row_id: UUID) -> None:
    raise SystemExit(1)


async def cancels_itself(session: AsyncSession, row_id: UUID) -> None:
    raise asyncio.CancelledError


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "act",
    [
        core_update,
        text_update,
        inside_a_select,
        holds_a_payment,
        refused_and_hidden,
        commits,
        commits_below,
        text_inside,
        lifts_the_limit,
        leaves,
        cancels_itself,
    ],
)
async def test_what_a_part_may_not_do_is_refused_and_tried_again_later(
    shop: Shop,
    monkeypatch: pytest.MonkeyPatch,
    act: Callable[[AsyncSession, UUID], Awaitable[None]],
) -> None:
    async def part(session: AsyncSession, row_id: UUID, now: datetime) -> None:
        await act(session, row_id)

    await shop.webhook("a", "failed", 0)
    before = await shop.attempt("a")
    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_failed_payment=part))
    async with shop.sessions.begin() as session:
        await shadow_parts.note_failed_payment(session, before.id, at=at(1))
    assert await run_jobs(shop) == 0
    assert (await shop.attempt("a")).error_reason == before.error_reason
    async with shop.sessions() as session:
        job = (
            await session.scalars(select(ShadowJob).where(ShadowJob.subject_id == before.id))
        ).one()
    assert (job.tries, job.done_at) == (1, None) and job.last_error


@pytest.mark.asyncio
async def test_a_round_ends_before_the_ledger_waits_for_long(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def part(session: AsyncSession, row_id: UUID, now: datetime) -> None:
        await asyncio.sleep(0.2)

    monkeypatch.setattr(shadow_parts, "PARTS", ShadowParts(after_failed_payment=part))
    monkeypatch.setattr(shadow_parts, "SECONDS_FOR_A_ROUND", 0.3)
    await shop.webhook("a", "failed", 0)
    attempt = await shop.attempt("a")
    async with shop.sessions.begin() as session:
        for minute in range(1, 6):
            await shadow_parts.note_failed_payment(session, attempt.id, at=at(minute))
    done = [await run_jobs(shop) for _ in range(3)]
    assert done == [2, 2, 2], "the rest of the jobs comes in the next rounds"


def test_each_switch_loads_its_own_part_and_a_faulty_file_is_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def part(*_: object) -> None: ...

    files: dict[str, Any] = {
        "app.services.shadow_diagnosis": SimpleNamespace(after_failed_payment=part),
        "app.services.shadow_learning": SimpleNamespace(after_decision=part),
    }

    def load(name: str) -> Any:
        if files[name] is None:
            raise ImportError(name)
        return files[name]

    switches = SimpleNamespace(shadow_diagnosis_enabled=False, shadow_learning_enabled=False)
    monkeypatch.setattr(shadow_parts, "get_settings", lambda: switches)
    monkeypatch.setattr(shadow_parts, "import_module", load)
    shadow_parts._load.cache_clear()
    try:
        assert shadow_parts.parts() == ShadowParts()
        switches.shadow_diagnosis_enabled = True
        assert shadow_parts.parts() == ShadowParts(after_failed_payment=part)
        switches.shadow_learning_enabled = True
        files["app.services.shadow_learning"] = None
        assert shadow_parts.parts() == ShadowParts(after_failed_payment=part)
    finally:
        shadow_parts._load.cache_clear()


# --- What the database refuses. -----------------------------------------------------------------


async def changed(shop: Shop, model: Any, row_id: UUID, **values: Any) -> bool:
    try:
        async with shop.sessions.begin() as session:
            await session.execute(update(model).where(model.id == row_id).values(**values))
    except DBAPIError:
        return False
    return True


@pytest.mark.asyncio
async def test_a_fact_and_a_guess_have_their_own_tables_and_forms(shop: Shop) -> None:
    await shop.failed_case()
    purchase = await shop.purchase()
    for wrong in (
        {"causes": []},
        {"causes": ["wrong_details", "risk_check"]},
        {"causes": ["bad_luck"]},
        {"cited_facts": []},
        {"answer": "cannot_be_known"},
        {"answer": "surely"},
        {"favoured_cause": "risk_check"},
        {"gaps": "reason_missing"},
        {"facts_sha256": "x"},
    ):
        assert await refused(shop, diagnosis(purchase.id, **wrong)), wrong
    row = diagnosis(purchase.id)
    open_question = diagnosis(
        purchase.id,
        answer="hypothesis",
        causes=["risk_check", "declined_by_bank"],
        favoured_cause="risk_check",
        facts_sha256="b" * 64,
        number=2,
    )
    assert await refused(shop, diagnosis(purchase.id, answer="hypothesis", cited_facts=[]))
    assert not await refused(shop, row, open_question)
    same = {"number": 3, "facts_sha256": "b" * 64}
    assert await refused(shop, diagnosis(purchase.id, **same)), "nothing has changed"
    assert await refused(shop, diagnosis(purchase.id, number=5)), "a number is missing"
    # Facts may come back to what they were, for example when an outage is confirmed again.
    assert not await refused(shop, diagnosis(purchase.id, number=3))
    assert not await changed(shop, FailureDiagnosis, row.id, about="attempt_2")

    def guess(**changes: Any) -> FailureHypothesis:
        return FailureHypothesis(
            **{
                "diagnosis_id": open_question.id,
                "outcome": "citations_exist",
                "cause": "risk_check",
                "citations": [{"evidence_id": "e1", "field": "error_reason", "value": "x"}],
                "sentence": "The bank may have refused it.",
                "provider": "recorded",
                "model": "m",
                "prompt_sha256": DIGEST,
                "answered_at": at(2),
            }
            | changes
        )

    nothing = {"cause": None, "sentence": None, "citations": []}
    for wrong in (
        {"citations": []},
        {"cause": "bad_luck"},
        {"sentence": None},
        {"outcome": "discarded", "problem": "no_citation"},
        {"outcome": "failed", **nothing},
        {"input_tokens": -1},
        # Not among the causes that the rules left open, and not a question at all.
        {"cause": "wrong_details"},
        {"diagnosis_id": row.id, "cause": "wrong_details"},
    ):
        assert await refused(shop, guess(**wrong)), wrong
    assert not await refused(
        shop,
        guess(),
        guess(cause=None, citations=[], model="n"),
        guess(outcome="failed", problem="timeout", model="o", **nothing),
    )


@pytest.mark.asyncio
async def test_a_downtime_keeps_its_identity_and_never_begins_again(shop: Shop) -> None:
    def wrong_forms() -> list[ProviderDowntimeRecord]:
        return [
            downtime(shop, status="broken"),
            downtime(shop, severity="terrible"),
            downtime(shop, origin="webhook"),
            downtime(shop, severities=[]),
        ]

    try:
        for wrong in wrong_forms():
            assert await refused(shop, wrong)
        real, replay = downtime(shop), downtime(shop, origin="replay")
        assert not await refused(shop, real, replay), "a replay has a record of its own"
        assert await refused(shop, downtime(shop))

        async def change(**values: Any) -> bool:
            return await changed(shop, ProviderDowntimeRecord, real.id, **values)

        assert not await change(origin="replay")
        assert not await change(account_id="acc_other")
        assert not await change(confirmed_at=at(1))
        assert not await change(updated_at=at(1))
        assert await change(asks=3, last_asked_at=at(30))
        # An end counts also when its own clock says an earlier time.
        assert await change(status="resolved", updated_at=at(9), ends_at=at(9))
        assert not await change(status="started", updated_at=at(50))
    finally:
        async with shop.sessions.begin() as session:
            await session.execute(
                delete(ProviderDowntimeRecord).where(
                    ProviderDowntimeRecord.account_id == shop.account_id
                )
            )


@pytest.mark.asyncio
async def test_a_purchase_is_drawn_once_and_counted_only_after_the_wait(shop: Shop) -> None:
    await shop.failed_case()
    purchase = await shop.purchase()
    due = at(1) + timedelta(days=8)

    def outcome(**changes: Any) -> PurchaseOutcome:
        return PurchaseOutcome(
            **{
                "purchase_id": purchase.id,
                "version": 1,
                "result": "paid",
                "kept_minor": 500,
                "price_minor": 500,
                "currency": "INR",
                "due_at": due,
                "read_at": due,
            }
            | changes
        )

    assert await refused(shop, outcome()), "only an assigned purchase is counted"
    for wrong in (
        {"draw": 99_999},
        {"arm": "control"},
        {"control_ppm": 600_000, "arm": "control"},
        {"draw": 1_000_000},
        {"price_minor": 0},
        # Nobody is left alone for real before the owner says so.
        {"in_force": True},
    ):
        assert await refused(shop, assignment(purchase.id, **wrong)), wrong
    drawn = assignment(purchase.id)
    assert not await refused(shop, drawn)
    assert await refused(shop, assignment(purchase.id, generation=2)), "a second draw"
    assert not await changed(shop, ExperimentAssignment, drawn.id, generation=2)

    for wrong in (
        {"read_at": due - timedelta(seconds=1)},
        {"kept_minor": 501},
        {"kept_minor": 0},
        {"result": "not_paid"},
        {"result": "unknown"},
        {"version": 2},
        {"currency": "USD"},
        {"price_minor": 600},
        {"due_at": at(0), "read_at": at(0)},
    ):
        assert await refused(shop, outcome(**wrong)), wrong
    later = {"version": 2, "result": "returned", "kept_minor": 0}
    assert not await refused(shop, outcome(read_at=due + timedelta(days=1)))
    assert await refused(shop, outcome(**later)), "read before the version before it"
    assert not await refused(shop, outcome(**later, read_at=due + timedelta(days=2)))


@pytest.mark.asyncio
async def test_a_choice_keeps_exactly_the_probabilities_that_were_used(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await run_intake(shop, 30)
    purchase = await shop.purchase()
    async with shop.sessions() as session:
        decision_id = (
            await session.scalars(
                select(RecoveryDecisionRecord.id).where(
                    RecoveryDecisionRecord.purchase_id == purchase.id
                )
            )
        ).all()[0]

    good = [["z", 850_000], ["b", 50_000], ["c", 50_000], ["a", 50_000]]
    nothing = {"options": [], "fixed_option": None, "drawn": None, "drawn_ppm": None, "draw": None}

    def choice(**changes: Any) -> StrategyChoice:
        return StrategyChoice(
            **{
                "purchase_id": purchase.id,
                "recovery_decision_id": decision_id,
                "account_id": shop.account_id,
                "version": "recovery-strategy-v1",
                "arm": "contacted",
                "state": "exploring",
                "cause": "wrong_details",
                "amount_minor": 500,
                "options": good,
                "settings_used": {},
                "fixed_option": "z",
                "drawn": "b",
                "drawn_ppm": 50_000,
                "draw": 860_000,
                "beliefs": {},
                "wins": [],
                "basis": DIGEST,
                "value_status": "NOT_CALIBRATED",
                "ruling": "not_eligible",
                "chosen_at": at(31),
            }
            | changes
        )

    async def draw_group(arm: str) -> None:
        async with shop.sessions.begin() as session:
            for model in (StrategyChoice, ExperimentAssignment):
                await session.execute(delete(model).where(model.purchase_id == purchase.id))
            share = {"control_ppm": 500_000} if arm == "control" else {}
            session.add(assignment(purchase.id, account_id=shop.account_id, arm=arm, **share))

    assert await refused(shop, choice()), "no group was drawn"
    await draw_group("control")
    assert await refused(shop, choice()), "this customer is left alone"
    await draw_group("contacted")
    assert await refused(shop, choice(**nothing, arm="control"))
    sure = {"drawn": "z", "drawn_ppm": 1_000_000}
    for wrong in (
        {"options": [*good, ["e", 0]]},
        {"options": [["z", 900_000], ["b", 50_000]]},
        {"options": [["z", 1_050_000], ["b", -50_000]], "drawn": "z", "drawn_ppm": 1_050_000},
        {"options": [["z", 949_999.5], ["b", 50_000.5]], "drawn": "z", "drawn_ppm": 950_000},
        {"options": [["z", 1_000_000], ["b", None]], **sure},
        {"options": [["z", 1_000_000], ["z", 0]], **sure},
        {"options": {"z": 1_000_000}, **sure},
        {"options": [["z", 1_000_000], ["b", 0]], "drawn_ppm": 0},
        {"drawn_ppm": 850_000},
        {"drawn": "z", "drawn_ppm": 850_000},
        # Another option with the same probability, but the draw does not lead to it.
        {"drawn": "c"},
        {"draw": 0},
        {"fixed_option": "y"},
        {"drawn": None},
        {"state": "fixed"},
        {**nothing, "options": good},
        {**nothing, "fixed_option": "z"},
        {"in_force": True},
    ):
        assert await refused(shop, choice(**wrong)), wrong

    async def clear() -> None:
        async with shop.sessions.begin() as session:
            await session.execute(
                delete(StrategyChoice).where(StrategyChoice.purchase_id == purchase.id)
            )

    fixed = {"state": "fixed", "options": [["z", 1_000_000], ["b", 0]], **sure}
    for right in (nothing, fixed):
        assert not await refused(shop, choice(**right)), right
        await clear()
    await draw_group("control")
    assert not await refused(shop, choice(**nothing, arm="control"))
    await draw_group("contacted")
    stored_choice = choice()
    assert not await refused(shop, stored_choice)
    assert await refused(shop, choice()), "one choice for each purchase"
    async with shop.sessions() as session:
        kept = await session.get_one(StrategyChoice, stored_choice.id)
        assert kept.options == good, "in the order of the draw"

    async def change(**values: Any) -> bool:
        return await changed(shop, StrategyChoice, stored_choice.id, **values)

    assert not await change(drawn="z", drawn_ppm=850_000)
    # The policy is asked again after the choice. Its answer is added once.
    assert await change(policy_answer="allow")
    assert not await change(policy_answer="deny")


@pytest.mark.asyncio
async def test_a_new_share_starts_a_new_calculation(shop: Shop) -> None:
    def setting(version: int, **changes: Any) -> LearningSetting:
        return LearningSetting(
            **{
                "account_id": shop.account_id,
                "version": version,
                "generation": 1,
                "changed_by": "owner",
                "changed_at": at(version),
            }
            | changes
        )

    try:
        assert await refused(shop, setting(1, control_ppm=500_001))
        assert await refused(shop, setting(1, floor_ppm=250_000))
        assert await refused(shop, setting(1, allowed_state="exploring"))
        # Without a row a shop is generation 1 with nobody left alone.
        assert await refused(shop, setting(1, control_ppm=100_000))
        first = setting(1)
        assert not await refused(shop, first)
        async with shop.sessions() as session:
            row = await session.get_one(LearningSetting, first.id)
            # Off at the start: nobody is left alone, and the fixed rule decides.
            assert (row.control_ppm, row.state, row.allowed_state) == (0, "fixed", None)
        assert await refused(shop, setting(2, control_ppm=100_000))
        assert await refused(shop, setting(1, generation=2))
        # Two people change it at the same moment: one of them must look again.
        both = await asyncio.gather(
            *(refused(shop, setting(2, control_ppm=share, generation=2)) for share in (1, 2))
        )
        assert sorted(both) == [False, True]
        assert not await changed(shop, LearningSetting, first.id, control_ppm=1)
    finally:
        async with shop.sessions.begin() as session:
            await session.execute(
                delete(LearningSetting).where(LearningSetting.account_id == shop.account_id)
            )


# --- The fallback check of links takes turns (T-54). --------------------------------------------


@pytest.mark.asyncio
async def test_every_open_link_gets_its_turn_when_one_is_read_at_a_time(shop: Shop) -> None:
    other = replace(
        shop,
        account_id=f"acc_other_{uuid4().hex}",
        order_id=f"order_{uuid4().hex}",
        links=FakePaymentLinks(),
    )
    try:
        _, first = await shop.case_with_link()
        _, second = await other.case_with_link()
        # Other rows of this database would only make the test longer.
        async with shop.sessions.begin() as session:
            await session.execute(
                update(RecoveryAction)
                .where(RecoveryAction.id.not_in((first, second)))
                .values(outcome_checked_at=at(5_000))
            )
            # Made one after the other. In the same minute only the random ID would decide.
            for number, action_id in enumerate((first, second)):
                await session.execute(
                    update(RecoveryAction)
                    .where(RecoveryAction.id == action_id)
                    .values(completed_at=at(number))
                )
        turns = []
        for minute in range(4):
            async with shop.sessions() as session:
                turns += await discover_reconcilable_recovery_action_ids(
                    session, reference_time=at(minute), batch_size=1
                )
            await run_recovery_outcome_batch(
                shop.sessions,
                provider=(shop if turns[-1] == first else other).links.provider,
                reference_time=at(10 + minute),
                batch_size=1,
            )
        assert turns == [first, second, first, second]
        # A link made just now joins the end. It does not go before one that waits since minutes.
        async with shop.sessions.begin() as session:
            await session.execute(
                update(RecoveryAction)
                .where(RecoveryAction.id == second)
                .values(outcome_checked_at=None, completed_at=at(500))
            )
        async with shop.sessions() as session:
            assert await discover_reconcilable_recovery_action_ids(
                session, reference_time=at(501), batch_size=1
            ) == (first,)
        assert (
            await discover_reconcilable_recovery_action_ids(
                session, reference_time=at(9), batch_size=0
            )
            == ()
        )
    finally:
        await other.cleanup()
