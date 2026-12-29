"""One message as a person sees it: what the rules read, what an AI read, our verdict, what is open.

PostgreSQL and the real entry. The provider is a stand-in, and its gate is passed by this test only.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import update

from app.db.models.customer_message import CustomerMessage
from app.domain.customer_messages.ai_modes import ReaderOutcome, outcome_of
from app.services.customer_message_ai_service import AIReadingPolicy, outside_reader
from app.services.customer_message_ai_service import run_next_reading as run
from app.services.customer_message_service import forget_expired_message_texts
from app.services.promise_runtime import look_after_promises
from tests.test_customer_message_ai_integration import (
    ANSWER,
    FakeProvider,
    Kind,
    allowed,
    choose,
    clean_queue,
    failure,
    say,
    stored,
)
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_shop_runtime_integration import OTHER, Runtime, runtime

__all__ = ["clean_queue", "runtime", "shop"]
PATH = "/recovery/customer-messages"


def quoting(*claims: tuple[str, str], **more: object) -> dict[str, object]:
    return (
        ANSWER
        | {
            "claims": [
                {"kind": kind, "certainty": "stated", "quote": quote} for kind, quote in claims
            ]
        }
        | more
    )


async def said(shop: Shop, words: str, *steps: object, ai: bool = True) -> UUID:
    """The entry uses the real time, so the message is one of now. ``steps``: what is answered."""
    now = datetime.now(UTC)
    minute = (now - at(0)).total_seconds() / 60
    message_id = (await say(shop, words, minute, ai=ai)).message_id
    if steps:
        outside = allowed(FakeProvider(*steps))
        await choose(shop, outside)
        await run(shop.sessions, outside=outside, policy=AIReadingPolicy(), clock=lambda: now)
    return message_id


async def shown(runtime: Runtime, message_id: UUID, **more: Any) -> Any:
    more = {"account_id": runtime.shop.account_id} | more
    (found,) = (await runtime.look(PATH, message_id=str(message_id), **more))["messages"]
    return found


@pytest.mark.asyncio
async def test_one_message_shows_both_readings_our_verdict_and_what_is_open(
    runtime: Runtime,
) -> None:
    shop = runtime.shop
    await shop.failed_case()
    words = "Rahul Sharma here, I paid it. Enough of this now, my number is 98765 43210"
    message_id = await said(
        shop,
        words,
        quoting(("payment_made", "[name] here, I paid it"), ("stop_contact", "Enough of this now")),
    )
    found = await shown(runtime, message_id)
    text = found["text"]
    assert "98765" not in str(found) and "[phone]" in text

    rules, ai = found["readings"]
    assert (rules["source"]["kind"], rules["shadow"]) == ("rules", False)
    assert (ai["source"]["kind"], ai["shadow"], ai["outcome"]) == ("ai_reading", True, "read")
    assert ai["reader"].startswith("single_call/p1+v2:fake-")
    # The rules stay on top. What only the AI read stands in its own reading.
    assert [claim["kind"] for claim in found["claims"]] == ["payment_made"]
    assert rules["claims"] == found["claims"]
    paid, stop = ai["claims"]
    # The provider saw "[name]". The words shown are those of the stored text, in their place.
    assert (paid["kind"], paid["quote"]) == ("payment_made", "Rahul Sharma here, I paid it")
    assert (stop["kind"], stop["quote"], stop["verdict"]) == (
        "stop_contact",
        "Enough of this now",
        "own_word",
    )
    assert all(claim["quote"] in text for claim in (*rules["claims"], *ai["claims"]))
    # Every payment we know failed before this message, so nothing supports it.
    assert paid["verdict"] != "supported"
    assert (found["ai_outcome"], found["contact"]) == ("read", "waits")
    assert found["ai_comparison"]["receipt"]["changed"] == "nothing"
    assert [item["question"] for item in found["person_decides"]] == [
        "read_the_message",
        "is_it_a_stop",
    ]
    assert found["person_decides"][1]["because"] == [ai["reader"]]
    assert found["contact_stopped"] is False

    # The verdict is the one of this moment, with the evidence that carries it.
    minute = (datetime.now(UTC) - at(0)).total_seconds() / 60
    await shop.webhook("b", "captured", minute)
    now_paid = (await shown(runtime, message_id))["readings"][1]["claims"][0]
    assert now_paid["verdict"] == "supported" and now_paid["evidence_ids"]

    answer = await runtime.act(
        f"/recovery/noticed-stops/{message_id}/review",
        decision="stop",
        operator_id="asha",
        reason="They want silence",
    )
    assert answer.status_code == 200
    decided = await shown(runtime, message_id)
    assert decided["contact"] == "ended"
    assert "is_it_a_stop" not in [item["question"] for item in decided["person_decides"]]


@pytest.mark.asyncio
async def test_only_a_reviewer_sees_it_and_only_under_its_own_shop(runtime: Runtime) -> None:
    shop = runtime.shop
    await shop.failed_case()
    message_id = await said(shop, "I paid", ai=False)
    for headers in ({}, {"X-ReclaimRail-Reviewer-Token": "wrong"}):
        refused = await runtime.web.get(
            PATH, params={"message_id": str(message_id)}, headers=headers
        )
        assert refused.status_code == 401 and "I paid" not in refused.text
    asked = {"message_id": str(message_id), "account_id": OTHER}
    assert (await runtime.look(PATH, **asked))["messages"] == []
    everything = await runtime.look(PATH, account_id=OTHER, open_only=False, limit=100)
    assert {item["account_id"] for item in everything["messages"]} <= {OTHER}
    mine = await runtime.look(PATH, account_id=shop.account_id)
    assert [item["message_id"] for item in mine["messages"]] == [str(message_id)]


@pytest.mark.asyncio
async def test_after_the_time_of_a_text_no_word_of_it_comes_back(runtime: Runtime) -> None:
    shop = runtime.shop
    await shop.failed_case()
    words = "I paid it yesterday, enough of this now"
    message_id = await said(shop, words, quoting(("stop_contact", "enough of this now")))
    async with shop.sessions.begin() as session:
        await session.execute(
            update(CustomerMessage)
            .where(CustomerMessage.id == message_id)
            .values(
                received_at=datetime.now(UTC) - timedelta(days=31),
                text_expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
        )
    # Before the clean-up, and after it.
    for text in (words, None):
        assert (await stored(shop, message_id)).text == text
        found = await shown(runtime, message_id)
        assert found["text"] is None
        assert [claim["quote"] for item in found["readings"] for claim in item["claims"]] == [
            None,
            None,
        ]
        assert "enough" not in str(found) and "yesterday" not in str(found)
        # What was understood stays, and a person can still decide.
        assert found["readings"][1]["claims"][0]["kind"] == "stop_contact"
        await forget_expired_message_texts(shop.sessions, now=datetime.now(UTC), batch_size=10_000)


@pytest.mark.asyncio
async def test_words_are_not_shown_from_a_text_that_nobody_read(runtime: Runtime) -> None:
    """The places belong to one text. Another text under the same message shows no quotes."""
    shop = runtime.shop
    await shop.failed_case()
    message_id = await said(shop, "I paid it", ai=False)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(CustomerMessage)
            .where(CustomerMessage.id == message_id)
            .values(text="It was never paid")
        )
    found = await shown(runtime, message_id)
    assert [claim["quote"] for claim in found["claims"]] == [None]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("words", "steps", "outcome", "reason"),
    [
        ("I paid it", None, "absent", None),
        ("I paid it", (), "waiting", None),
        ("my aadhaar is with you, I paid it", (ANSWER,), "not_sent", None),
        ("I paid it", (failure(Kind.ACCESS_DENIED),), "failed", "provider_access_denied"),
        ("I paid it", ("not json",), "refused", "malformed_answer"),
        ("I paid it", (quoting(("dispute", "I want it back")),), "refused", "invalid_reading"),
        (
            "I paid it",
            (ANSWER | {"understood": "nothing"},),
            "abstained",
            "the_model_did_not_understand",
        ),
        ("I paid it", (ANSWER,), "read", None),
    ],
)
async def test_what_came_of_asking_is_always_said(
    runtime: Runtime, words: str, steps: tuple[object, ...] | None, outcome: str, reason: str | None
) -> None:
    shop = runtime.shop
    await shop.failed_case()
    message_id = await said(shop, words, *(steps or ()), ai=steps is not None)
    found = await shown(runtime, message_id)
    assert found["ai_outcome"] == outcome
    readings = found["readings"]
    assert readings[0]["source"]["kind"] == "rules"
    if outcome in {"failed", "refused", "abstained", "read"}:
        assert readings[1]["reason"] == reason and readings[1]["claims"] == []
    else:
        assert len(readings) == 1
    # Whatever came of it, the rules and the open decision are the same.
    assert found["claims"][0]["kind"] == "payment_made" and found["contact"] == "waits"


@pytest.mark.asyncio
async def test_a_missing_gate_and_an_open_day_are_said_too(runtime: Runtime) -> None:
    shop = runtime.shop
    await shop.failed_case()
    message_id = await said(shop, "I will pay tomorrow")
    outside = outside_reader(FakeProvider())
    await choose(shop, outside)
    await run(
        shop.sessions, outside=outside, policy=AIReadingPolicy(), clock=lambda: datetime.now(UTC)
    )
    before = await shown(runtime, message_id)
    assert (before["ai_outcome"], before["ai_comparison"]["reason"]) == (
        "not_allowed",
        "gate_missing:budget_approved_by_the_owner",
    )
    assert (before["person_decides"], before["contact"]) == ([], "goes_on")
    await look_after_promises(
        shop.sessions, settings=runtime.settings, clock=lambda: datetime.now(UTC)
    )
    after = await shown(runtime, message_id)
    assert [item["question"] for item in after["person_decides"]] == ["which_day"]
    assert after["contact"] == "waits"


def test_a_missing_answer_is_never_called_a_reading() -> None:
    for reading, job, outcome in (
        (("failed", "not_asked:budget_approved_by_the_owner"), None, ReaderOutcome.NOT_ALLOWED),
        (("failed", "provider_timeout"), None, ReaderOutcome.FAILED),
        (None, ("fell_back", "limit_reached:shop_ai_calls", 0), ReaderOutcome.NOT_SENT),
        (None, ("fell_back", "limit_reached:shop_ai_calls", 1), ReaderOutcome.FAILED),
        (None, ("fell_back", "switched_off", 0), ReaderOutcome.NOT_ALLOWED),
        (None, ("fell_back", "mode_cannot_be_read", 0), ReaderOutcome.NOT_ALLOWED),
        (None, ("fell_back", "gave_up_after:provider_timeout", 2), ReaderOutcome.FAILED),
        (None, ("running", None, 1), ReaderOutcome.WAITING),
    ):
        assert outcome_of(reading=reading, job=job) is outcome
