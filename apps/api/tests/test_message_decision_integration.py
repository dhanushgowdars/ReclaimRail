"""A person decides before they see what a model read (P4). TEST: PostgreSQL and the real entry.

No model is asked. The stand-in's gate is passed by this test only.
"""

import asyncio
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.config import Settings, get_settings
from app.db.models.contact_permission import ContactPermission
from app.db.models.customer_message import CustomerMessage
from app.db.models.message_shadow import MessageDecision, MessageReviewRequest
from app.db.models.recovery_receipt import RecoveryReceipt
from app.domain.customer_messages.ai_modes import AIMode
from app.domain.customer_messages.claims import Caution
from app.domain.purchase_investigation.message_step import Step
from app.evaluation.missed_stops.product import count_in_product
from app.mcp_guard import GuardTools
from app.services import message_question
from app.services.customer_message_ai_service import (
    AIReadingPolicy,
    JobResult,
    run_next_reading,
)
from app.services.message_decision_service import PersonsAnswer, decide, open_message
from app.services.noticed_stop_service import list_noticed_stops
from app.services.recovery_receipt_service import issue_due_receipts
from tests.test_customer_message_ai_integration import (
    ANSWER,
    UNCLEAR,
    FakeProvider,
    allowed,
    choose,
    clean_queue,
    money_and_contact,
    say,
    work,
)
from tests.test_message_assist_integration import MORE, UNDERSTOOD, assisting, heard
from tests.test_message_reading_entry_integration import quoting, said, shown
from tests.test_message_shadow_integration import rows_of_every_table
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_recovery_decision_integration import failed_case, sweep
from tests.test_shop_runtime_integration import OTHER, REVIEWER, Runtime, runtime

__all__ = ["clean_queue", "runtime", "shop"]  # Shared fixtures.
pytestmark = pytest.mark.asyncio

PATH = "/recovery/customer-messages"
STOP_SEEN = quoting(("stop_contact", "Size chart bhej do"))
NOTHING = {"meant": [], "payment_answer": "none", "step": "go_on", "operator_id": "asha"}
STOP = NOTHING | {"meant": ["stop_contact"], "step": "stop"}
AFTERWARDS = "What a model read is shown after your decision."


@pytest.fixture
def asks(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def put(on: bool = True, *, sample: bool = False) -> None:
        settings = get_settings().model_copy(update={"customer_message_decisions_enabled": on})
        monkeypatch.setattr(message_question, "get_settings", lambda: settings)
        monkeypatch.setattr(message_question, "in_sample", lambda _: sample)

    return put


async def asked(shop: Shop, message_id: UUID) -> MessageReviewRequest | None:  # noqa: F811
    async with shop.sessions() as session:
        return await session.get(MessageReviewRequest, message_id)


async def decisions(shop: Shop, message_id: UUID) -> list[MessageDecision]:  # noqa: F811
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(MessageDecision)
                .where(MessageDecision.message_id == message_id)
                .order_by(MessageDecision.number)
            )
        )


async def undecided(runtime: Runtime) -> list[str]:  # noqa: F811
    found = await runtime.look(f"{PATH}/undecided", account_id=runtime.shop.account_id)
    assert found["total_count"] == len(found["messages"])
    return [item["message_id"] for item in found["messages"]]


async def opened(runtime: Runtime, message_id: UUID, who: str = "asha") -> Any:  # noqa: F811
    answer = await runtime.act(f"{PATH}/{message_id}/open", operator_id=who)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_off_is_the_default_and_asks_nobody(runtime: Runtime) -> None:  # noqa: F811
    assert Settings.model_fields["customer_message_decisions_enabled"].default is False
    await runtime.shop.failed_case()
    message_id = await said(runtime.shop, UNCLEAR, STOP_SEEN)
    assert await asked(runtime.shop, message_id) is None
    found = await shown(runtime, message_id)
    assert found["shown_after_the_decision"] is None and len(found["readings"]) == 2
    listed = await runtime.look(f"{PATH}/undecided")
    assert listed["asks_people"] is False and str(message_id) not in str(listed)
    assert (await runtime.act(f"{PATH}/{message_id}/open", operator_id="asha")).status_code == 409


@pytest.mark.parametrize("sample", [False, True])
async def test_marked_messages_are_asked_about_and_others_only_by_the_sample(
    shop: Shop,  # noqa: F811
    asks: Callable[..., None],
    sample: bool,
) -> None:
    asks(sample=sample)
    await shop.failed_case()
    marked = await asked(shop, (await say(shop, UNCLEAR, 5)).message_id)
    assert marked is not None and (marked.because, marked.asked_at) == ("marked", at(5))
    plain = (await say(shop, "Thanks", 6)).message_id
    request = await asked(shop, plain)
    assert (request.because if request is not None else None) == ("sample" if sample else None)
    async with shop.sessions() as session:
        stored = await session.get_one(CustomerMessage, plain)
    # Being asked about holds nothing back.
    assert (stored.review_reasons, stored.pause_due_at, stored.contact_stopped) == ([], None, False)


@pytest.mark.parametrize("words", ["STOP", "I already paid", UNCLEAR, "Thanks", "Kal karunga"])
async def test_asking_changes_nothing_else(
    shop: Shop,  # noqa: F811
    asks: Callable[..., None],
    words: str,
) -> None:
    await shop.failed_case()
    await shop.allow_contact()
    changed: list[set[str]] = []
    kept: list[object] = []
    outside = allowed(FakeProvider(ANSWER))
    for on, minute in ((False, 5), (True, 7)):
        asks(on, sample=True)
        before = await rows_of_every_table(shop)
        permissions = (await money_and_contact(shop))[2]
        message = await say(shop, words, minute, ai=True)
        assert await work(shop, outside, minute + 1) is JobResult.COMPARED
        after = await rows_of_every_table(shop)
        changed.append({name for name in after if after[name] != before[name]})
        now = await money_and_contact(shop)
        async with shop.sessions() as session:
            row = await session.get_one(CustomerMessage, message.message_id)
        kept.append(
            (
                *now[:2],
                now[2] == permissions,
                *now[3:],
                row.contact_stopped,
                row.review_reasons,
                row.pause_state,
                row.pause_due_at is None,
                row.payment_check_requested,
            )
        )
    assert kept[0] == kept[1]
    # A mode is chosen once, and a second stop or check of the same purchase can be known already.
    assert changed[1] - changed[0] == {"message_review_requests"}


def _same_words(found: dict[str, Any]) -> str:
    """Without what differs between any two messages: their IDs and times."""
    plain = json.dumps(found, sort_keys=True)
    plain = re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "ID", plain)
    return re.sub(r"\d{4}-\d\d-\d\dT[0-9:.]+(Z|\+00:00)", "TIME", plain)


async def test_no_answer_tells_what_a_model_read_or_that_it_did(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    shop = runtime.shop
    asks()
    case_id = await shop.failed_case()
    outside = allowed(FakeProvider(STOP_SEEN, ANSWER, "no answer"))
    await choose(shop, outside)
    messages = [await said(shop, UNCLEAR, ai=False)]
    for _ in range(3):
        messages.append(await said(shop, UNCLEAR))
        now = datetime.now(UTC)
        await run_next_reading(
            shop.sessions, outside=outside, policy=AIReadingPolicy(), clock=lambda now=now: now
        )
    one_by_one = [await shown(runtime, message_id) for message_id in messages]
    assert len({_same_words(found) for found in one_by_one}) == 1, one_by_one
    first = one_by_one[0]
    assert first["shown_after_the_decision"] == AFTERWARDS == first["explanation"]["ai"]
    assert (first["ai_outcome"], first["ai_comparison"]) == (None, None)
    assert {"question": "is_it_a_stop", "because": ["asked_about_every_message"]} in first[
        "person_decides"
    ]
    boxes = [(await opened(runtime, message_id))["message"] for message_id in messages]
    assert len({_same_words(found) for found in boxes}) == 1, boxes
    for message_id in messages:
        refused = await runtime.act(
            f"/recovery/noticed-stops/{message_id}/review",
            decision="stop",
            operator_id="asha",
            reason="They want silence",
        )
        assert refused.status_code == 409 and "question" in refused.text

    await shop.plan(case_id)
    await issue_due_receipts(shop.sessions, reference_time=datetime.now(UTC))
    everywhere = [
        await runtime.look("/recovery/noticed-stops", open_only=False),
        await runtime.look("/recovery/promises", open_only=False),
        await runtime.look(f"{PATH}/undecided", account_id=shop.account_id),
        await runtime.look(PATH, account_id=shop.account_id, recovery_case_id=str(case_id)),
        *[
            await runtime.look(path)
            for path in (
                f"/recovery/dashboard/cases/{case_id}",
                f"/recovery/dashboard/cases/{case_id}/decisions",
            )
        ],
    ]
    for page in everywhere[:3]:
        assert "stop_contact" not in str(page) and "single_call" not in str(page)
    for page in everywhere:
        for word in ("fake-", "model-that-answered", "model-asked-for", "ai_compared", "only_ai"):
            assert word not in str(page), (word, page)
    assert everywhere[0]["noticed_stops"] == []
    async with shop.sessions() as session:
        receipt_id = await session.scalar(
            select(RecoveryReceipt.id).where(RecoveryReceipt.recovery_case_id == case_id)
        )
    address = f"/recovery/dashboard/receipts/{receipt_id}"
    hidden = await runtime.web.get(address, headers={"X-ReclaimRail-Reviewer-Token": REVIEWER})
    assert hidden.status_code == 409, hidden.text

    for message_id in messages:
        answer = await runtime.act(f"{PATH}/{message_id}/decision", **NOTHING)
        assert answer.status_code == 200, answer.text
    after = [await shown(runtime, message_id) for message_id in messages]
    assert [item["ai_outcome"] for item in after] == ["absent", "read", "read", "refused"]
    assert all(item["shown_after_the_decision"] is None for item in after)
    assert "single_call" in str(after[1]["readings"])
    (noticed,) = (await runtime.look("/recovery/noticed-stops"))["noticed_stops"]
    assert noticed["message_id"] == str(messages[1])
    assert "message_readings" in str(await runtime.look(address))
    assert "ai_compared" in str(await runtime.look(f"/recovery/dashboard/cases/{case_id}"))


async def test_a_stop_only_the_model_saw_stands_first_and_a_person_ends_contact(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    shop = runtime.shop
    asks()
    await shop.failed_case()
    await shop.allow_contact()
    paid = await said(shop, "I already paid", ai=False)
    words = "Thanks"
    seen = await said(shop, words, quoting(("stop_contact", words)))
    request = await asked(shop, seen)
    assert request is not None and request.because == "marked"
    assert await undecided(runtime) == [str(seen), str(paid)]
    assert (await shown(runtime, seen))["contact_stopped"] is False
    await opened(runtime, seen)
    answer = await runtime.act(f"{PATH}/{seen}/decision", **STOP)
    assert answer.status_code == 200, answer.text
    assert answer.json()["saw_the_model_first"] is False
    found = await shown(runtime, seen)
    assert (found["contact"], found["contact_stopped"]) == ("ended", True)
    assert await undecided(runtime) == [str(paid)]
    (noticed,) = (await runtime.look("/recovery/noticed-stops", open_only=False))["noticed_stops"]
    assert noticed["review"]["decision"] == "stop"

    # A correction is written down. It ends no stop, and number 1 stays what it was.
    assert (await runtime.act(f"{PATH}/{seen}/decision", **NOTHING)).json()["number"] == 2
    assert [item.step for item in await decisions(shop, seen)] == ["stop", "go_on"]
    assert (await shown(runtime, seen))["contact"] == "ended"


@pytest.mark.parametrize("refused", [False, True], ids=["before_the_answer", "no_stop"])
async def test_standing_first_is_no_opt_out(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
    refused: bool,
) -> None:
    """A model saw a stop in a message that the rules marked for another reason (T-199)."""
    shop = runtime.shop
    asks()
    await shop.failed_case()
    await shop.allow_contact()
    older = await said(shop, "I already paid", ai=False)
    before = (await money_and_contact(shop), await rows_of_every_table(shop))
    words = "I already paid"
    first = await said(shop, words, quoting(("stop_contact", words)))
    found = await runtime.look(f"{PATH}/undecided", account_id=shop.account_id)
    assert found["effect_of_the_order"] == "none"
    assert [item["message_id"] for item in found["messages"]] == [str(first), str(older)]
    # The place is all that differs. The answer itself is as hidden as everywhere.
    one, other = found["messages"]
    assert _same_words(one) == _same_words(other)
    if refused:
        await opened(runtime, first)
        answer = await runtime.act(f"{PATH}/{first}/decision", **(NOTHING | {"step": "person"}))
        assert answer.status_code == 200, answer.text
    # No stop is written. The message holds contact for the reason that the rules gave.
    assert await money_and_contact(shop) == before[0]
    after = await rows_of_every_table(shop)
    for table in ("contact_permissions", "noticed_stop_reviews"):
        assert after[table] == before[1][table]
    now = await shown(runtime, first)
    assert (now["contact_stopped"], now["contact"]) == (False, "waits")


async def test_only_a_stop_has_an_effect_and_going_on_ends_no_pause(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    shop = runtime.shop
    asks()
    await shop.failed_case()
    message_id = await said(shop, UNCLEAR)
    await opened(runtime, message_id)
    before = await rows_of_every_table(shop)
    assert (await runtime.act(f"{PATH}/{message_id}/decision", **NOTHING)).status_code == 200
    after = await rows_of_every_table(shop)
    assert {name for name in after if after[name] != before[name]} <= {
        "message_decisions",
        "recovery_audit_events",
        "recovery_cases",
    }
    found = await shown(runtime, message_id)
    assert (found["contact"], found["needs_person"]) == ("waits", True)


async def test_two_people_at_once_give_one_opening_and_one_first_decision(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    shop = runtime.shop
    asks()
    await shop.failed_case()
    message_id = await said(shop, UNCLEAR)
    both = await asyncio.gather(*[opened(runtime, message_id, who) for who in ("asha", "ravi")])
    assert both[0]["opened_by"] == both[1]["opened_by"]
    path = f"{PATH}/{message_id}/decision"
    answers = await asyncio.gather(
        *[
            runtime.act(path, **body)
            for body in (STOP, NOTHING | {"operator_id": "ravi"}, STOP | {"operator_id": "mira"})
        ]
    )
    assert sorted(item.json()["number"] for item in answers) == [1, 2, 3]
    async with shop.sessions() as session:
        stops = await session.scalar(
            select(func.count())
            .select_from(ContactPermission)
            .where(ContactPermission.purchase_id == (await shop.purchase()).id)
        )
    assert stops == 1


async def test_what_was_visible_before_the_question_is_said_by_the_server(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    """The model read it, nobody was asked, and everybody could see it. A later reading asks."""
    shop = runtime.shop
    asks(False)
    await shop.failed_case()
    message_id = await said(shop, UNCLEAR, STOP_SEEN)
    asks()
    async with shop.sessions.begin() as session:
        message = await session.get_one(CustomerMessage, message_id)
        await message_question.ask_about(
            session,
            message_id=message_id,
            account_id=shop.account_id,
            caution=Caution(stop_contact=True, check_payment=False, review=()),
            at=message.received_at + timedelta(seconds=1),
        )
    await opened(runtime, message_id)
    answer = await runtime.act(f"{PATH}/{message_id}/decision", **STOP)
    assert answer.json()["saw_the_model_first"] is True


async def test_what_is_refused(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    shop = runtime.shop
    asks()
    await shop.failed_case()
    message_id = await said(shop, UNCLEAR)
    path = f"{PATH}/{message_id}"
    assert (await runtime.act(f"{path}/decision", **NOTHING)).status_code == 409
    assert (await runtime.act(f"{path}/open", token="wrong", operator_id="x")).status_code in {
        401,
        403,
    }
    found = await opened(runtime, message_id)
    assert found["decisions"] == [] and found["payments"]
    own = found["payments"][0]["payment_id"]
    for wrong in (
        {"payment_answer": "one"},
        {"payment_answer": "one", "payment_id": "pay_of_somebody_else"},
        {"payment_id": own},
        {"meant": ["stop_contact"]},
        {"step": "stop"},
        {"step": "refund"},
        {"meant": ["payment_made", "payment_made"]},
        {"operator_id": " "},
        {"saw_the_model_first": False},
    ):
        answer = await runtime.act(f"{path}/decision", **(NOTHING | wrong))
        assert answer.status_code == 422, (wrong, answer.text)
    assert await decisions(shop, message_id) == []
    right = {"meant": ["payment_made"], "payment_answer": "one", "payment_id": own}
    assert (await runtime.act(f"{path}/decision", **(NOTHING | right))).status_code == 200
    assert (await runtime.act(f"{PATH}/{uuid4()}/open", operator_id="asha")).status_code == 404
    other = await runtime.look(f"{PATH}/undecided", account_id=OTHER)
    assert other["messages"] == []


async def test_a_reading_with_an_effect_is_not_hidden_and_the_answer_is_not_called_independent(
    shop: Shop,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    """ "assist": a person has to see why contact waits. So their answer is no blind measure."""
    asks()
    await shop.failed_case()
    message_id, _, result = await heard(shop, UNDERSTOOD, quoting(("stop_contact", MORE)))
    assert result is JobResult.COMPARED and await asked(shop, message_id) is not None
    async with shop.sessions.begin() as session:
        noticed = await list_noticed_stops(session, open_only=True, now=at(6), limit=100)
        assert message_id in {item.message_id for item in noticed}
        found = await open_message(session, message_id=message_id, operator_id="asha", now=at(6))
        assert found.message.shown_after_the_decision is None
        assert found.message.ai_outcome == "read"
        decision = await decide(
            session,
            message_id=message_id,
            answer=PersonsAnswer((), "none", None, Step.PERSON),
            operator_id="asha",
            now=at(7),
        )
        assert decision.saw_the_model_first is True


async def test_the_count_of_missed_stops_says_what_it_does_not_count_yet(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    shop = runtime.shop
    asks()
    await shop.failed_case()
    message_id = await said(shop, UNCLEAR, STOP_SEEN)

    async def counts() -> tuple[int, int, int]:
        now = datetime.now(UTC)
        async with shop.sessions() as session:
            found = await count_in_product(
                session, account_id=shop.account_id, since=now - timedelta(days=1), until=now
            )
        every = found["all"]
        return (
            every["visible"],
            every["noticed_and_not_decided"],
            every["counted_after_a_person_decides"],
        )

    assert await counts() == (0, 0, 1)
    await opened(runtime, message_id)
    await runtime.act(f"{PATH}/{message_id}/decision", **NOTHING)
    assert await counts() == (1, 1, 0)


async def test_what_a_model_with_an_effect_says_after_the_opening_counts_as_seen(
    shop: Shop,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    """Hidden when it was opened, shown when it was decided. The server notices that."""
    asks()
    await shop.failed_case()
    message_id = (await say(shop, UNCLEAR, 5, ai=True)).message_id
    outside = assisting(FakeProvider(STOP_SEEN))
    await choose(shop, outside, AIMode.ASSIST)
    person = PersonsAnswer((), "none", None, Step.PERSON)
    async with shop.sessions.begin() as session:
        found = await open_message(session, message_id=message_id, operator_id="asha", now=at(5.1))
        assert found.message.ai_outcome is None
    assert await work(shop, outside, 5.2) is JobResult.COMPARED
    async with shop.sessions.begin() as session:
        again = await open_message(session, message_id=message_id, operator_id="ravi", now=at(6))
        assert again.message.ai_outcome == "read" and again.opened_by == "asha"
        for _ in range(2):
            decision = await decide(
                session, message_id=message_id, answer=person, operator_id="asha", now=at(7)
            )
            assert decision.saw_the_model_first is True


def _without_names(page: object) -> str:
    """A page without IDs, hashes and times: what is left has to be the same for both cases."""
    plain = json.dumps(page, sort_keys=True)
    plain = re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "ID", plain)
    plain = re.sub(r"[0-9a-f]{16,}", "HEX", plain)
    return re.sub(r"\d{4}-\d\d-\d\dT[0-9:.]+(Z|\+00:00)", "TIME", plain)


async def test_whole_pages_of_one_case_are_the_same_with_and_without_a_model(
    runtime: Runtime,  # noqa: F811
    asks: Callable[..., None],
) -> None:
    """The same case twice. Only in one of them a model read the message, and saw a stop."""
    asks()
    first = runtime.shop
    suffix = uuid4().hex
    second = Shop(
        sessions=first.sessions, account_id=f"acc_purchase_{suffix}", order_id=f"order_{suffix}"
    )
    header = {"X-ReclaimRail-Reviewer-Token": REVIEWER}
    seen: list[dict[str, str]] = []
    try:
        for shop, steps in ((second, ()), (first, (STOP_SEEN,))):  # noqa: F402

            async def report() -> dict[str, int]:
                found = await runtime.look("/recovery/dashboard/decision-report", days=90)
                return dict(found["language_only_shadow"])

            before = await report()
            case_id = await failed_case(shop)
            await issue_due_receipts(shop.sessions, reference_time=datetime.now(UTC))
            await said(shop, UNCLEAR, *steps, ai=bool(steps))
            minute = (datetime.now(UTC) - at(0)).total_seconds() / 60
            await sweep(shop, minute)
            await issue_due_receipts(shop.sessions, reference_time=datetime.now(UTC))
            after = await report()
            pages: dict[str, object] = {
                "messages": await runtime.look(
                    PATH, account_id=shop.account_id, recovery_case_id=str(case_id)
                ),
                "undecided": await runtime.look(f"{PATH}/undecided", account_id=shop.account_id),
                "case": await runtime.look(f"/recovery/dashboard/cases/{case_id}"),
                "decisions": await runtime.look(f"/recovery/dashboard/cases/{case_id}/decisions"),
                "receipts": await runtime.look(
                    "/recovery/dashboard/receipts", recovery_case_id=str(case_id)
                ),
                "receipts_of_the_shop": await runtime.look(
                    "/recovery/dashboard/receipts", account_id=shop.account_id
                ),
                "report": {
                    name: count - before.get(name, 0)
                    for name, count in after.items()
                    if count != before.get(name, 0)
                },
            }
            async with shop.sessions() as session:
                stored = list(
                    await session.scalars(
                        select(RecoveryReceipt)
                        .where(RecoveryReceipt.recovery_case_id == case_id)
                        .order_by(RecoveryReceipt.receipt_number)
                    )
                )
            # The one from before the message stays readable, the later one waits everywhere.
            assert len(stored) == 2
            agent = GuardTools(
                shop.account_id,
                guard=cast(Any, None),
                facts=cast(Any, None),
                session_factory=shop.sessions,
                clock=lambda: datetime.now(UTC),
            )
            for receipt, status in zip(stored, (200, 409), strict=True):
                address = f"/recovery/dashboard/receipts/{receipt.id}"
                for path in (address, f"{address}/verification"):
                    answer = await runtime.web.get(path, headers=header)
                    assert answer.status_code == status, (path, answer.text)
                told = await agent.call("get_recovery_receipt", {"receipt_id": str(receipt.id)})
                assert told["available"] is (status == 200)
            assert len(pages["receipts"]["receipts"]) == 1  # type: ignore[index]
            assert pages["report"] == {"after_a_person_decides": 1}
            seen.append({name: _without_names(page) for name, page in pages.items()})
        for name in seen[0]:
            assert seen[0][name] == seen[1][name], name
    finally:
        await second.cleanup()
