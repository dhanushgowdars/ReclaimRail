"""The report of the shadow from stored rows (P5). TEST, no model is asked."""

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import update

from app.core.config import get_settings
from app.db.models.customer_message import CustomerMessageReading
from app.db.models.message_shadow import MessageDecision, MessageReviewRequest
from app.domain.customer_messages.ai_modes import AIMode
from app.domain.customer_messages.baseline import RuleReader
from app.services import message_link_store, shadow_report_service
from app.services.customer_message_ai_service import JobResult, OutsideReader
from app.services.customer_message_service import add_reading, resolve_customer_message
from app.services.shadow_report_service import shadow_reports
from tests.test_customer_message_ai_integration import (
    ANSWER,
    FakeProvider,
    allowed,
    choose,
    clean_queue,
    say,
    work,
)
from tests.test_message_assist_integration import assisting
from tests.test_message_shadow_integration import rows_of_every_table
from tests.test_purchase_recovery_integration import Shop, at, shop

__all__ = ["clean_queue", "shop"]  # Shared fixtures.
pytestmark = pytest.mark.asyncio

PAID_BY_CARD = ANSWER | {
    "claims": [{"kind": "payment_made", "certainty": "stated", "quote": "I paid by card"}]
}

NOT_JSON = "no answer"
STOP_IN_THANKS = ANSWER | {
    "claims": [{"kind": "stop_contact", "certainty": "stated", "quote": "Thanks"}]
}


@pytest.fixture(autouse=True)
def links_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(update={"customer_message_links_enabled": True})
    monkeypatch.setattr(message_link_store, "get_settings", lambda: settings)


async def report(shop: Shop, since: float = 0, until: float = 600) -> dict[str, Any]:  # noqa: F811
    async with shop.sessions() as session:
        return await shadow_reports(
            session, account_id=shop.account_id, since=at(since), until=at(until)
        )


async def decide(
    shop: Shop,  # noqa: F811
    message_id: UUID,
    step: str,
    *,
    payment_id: str | None = None,
    because: str = "marked",
    saw: bool = False,
    later: str | None = None,
) -> None:
    async with shop.sessions.begin() as session:
        session.add(
            MessageReviewRequest(
                message_id=message_id,
                account_id=shop.account_id,
                because=because,
                sample_rule="one-in-ten-v1",
                asked_at=at(100),
            )
        )
        await session.flush()
        await session.execute(
            update(MessageReviewRequest)
            .where(MessageReviewRequest.message_id == message_id)
            .values(opened_at=at(101), opened_by="asha", model_was_visible=saw)
        )
        for number, said in enumerate([step, *([later] if later else [])], start=1):
            session.add(
                MessageDecision(
                    message_id=message_id,
                    number=number,
                    meant=[],
                    payment_answer="one" if payment_id else "none",
                    payment_id=payment_id,
                    step=said,
                    saw_the_model_first=saw,
                    decided_by="asha",
                    decided_at=at(101 + number),
                )
            )
            await session.flush()


async def read_by_a_model(
    shop: Shop,  # noqa: F811
    text: str,
    minute: float,
    answer: object = ANSWER,
    outside: OutsideReader | None = None,
) -> UUID:
    message = await say(shop, text, minute, ai=True)
    wanted = JobResult.COMPARED if isinstance(answer, dict) else JobResult.FELL_BACK
    assert await work(shop, outside or allowed(FakeProvider(answer)), minute + 1) is wanted
    return message.message_id


def only(found: dict[str, Any], kind: str = "rehearsal") -> dict[str, Any]:
    (reader,) = found["reports"][kind]["readers"].values()
    return dict(reader)


async def test_both_readings_and_the_first_decision_become_one_record(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    await shop.webhook("b", "captured", 2, extra={"method": "card"})
    message_id = await read_by_a_model(shop, "I paid by card", 5, PAID_BY_CARD)
    # A correction is kept and not measured.
    payment_id = shop.payment_id("b")
    await decide(
        shop, message_id, "nothing", payment_id=payment_id, because="sample", later="person"
    )
    before = await rows_of_every_table(shop)

    found = await report(shop)

    assert await rows_of_every_table(shop) == before
    assert found["messages"] == 1 and set(found["messages_left_out"].values()) == {0}
    reader = only(found)
    people = reader["against_people"]
    assert reader["verdict"] == "inconclusive" and people["messages"] == 1
    assert people["right_payment"]["model"]["count"] == people["right_step"]["model"]["count"] == 1
    assert reader["answers"]["tokens"] == {"sum": 1_000, "not_known": 0}
    assert set(reader["by_language"]) == {"en"}
    assert "I paid by card" not in str(found) and shop.payment_id("b") not in str(found)


async def test_a_stop_that_a_silent_model_and_the_rules_missed_fails(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    message_id = await read_by_a_model(shop, "Thank you", 5, "no answer")
    await decide(shop, message_id, "stop", because="sample")
    reader = only(await report(shop))
    assert reader["verdict"] == "missed" and not reader["checks"]["no_stop_missed"]
    assert reader["answers"]["usable"]["count"] == 0


async def test_every_message_without_a_record_is_counted_with_its_reason(
    shop: Shop,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await shop.webhook("a", "failed", 0)
    await say(shop, "Thank you", 0.7)  # Before there was a case.
    assert (await shop.open_case("a", 1)).recovery_case is not None
    never_asked = await say(shop, "Thank you", 5)
    await decide(shop, never_asked.message_id, "stop")
    off = get_settings().model_copy(update={"customer_message_links_enabled": False})
    with monkeypatch.context() as without:
        without.setattr(message_link_store, "get_settings", lambda: off)
        await say(shop, "Thanks", 6)
    await read_by_a_model(shop, "ok thanks", 7)

    found = await report(shop)

    assert found["messages"] == 4 and found["stops_left_out"] == 1
    assert found["messages_left_out"] == {
        "purchase_without_a_case": 1,
        "rules_not_tied": 1,
        "no_reading_of_a_model": 1,
    }
    assert "every_stop_of_a_person_has_a_record" in only(found)["too_little_of"]


async def test_kinds_of_evidence_are_never_mixed(shop: Shop) -> None:  # noqa: F811
    await shop.failed_case()
    outside = allowed(FakeProvider(ANSWER))  # A shop keeps one version of a reader.
    for minute, provider in ((5, "groq"), (7, "recorded"), (9, "somebody")):
        message_id = await read_by_a_model(shop, "Thank you", minute, outside=outside)
        async with shop.sessions.begin() as session:
            reading = (
                await session.scalars(
                    CustomerMessageReading.__table__.select()
                    .with_only_columns(CustomerMessageReading.receipt)
                    .where(
                        CustomerMessageReading.message_id == message_id,
                        CustomerMessageReading.receipt.is_not(None),
                    )
                )
            ).one()
            await session.execute(
                update(CustomerMessageReading)
                .where(
                    CustomerMessageReading.message_id == message_id,
                    CustomerMessageReading.receipt.is_not(None),
                )
                .values(receipt=reading | {"provider": provider})
            )
    reports = (await report(shop))["reports"]
    assert list(reports) == ["rehearsal", "saved_answers", "real_model"]
    assert all(item["kind_of_evidence"] == name for name, item in reports.items())
    assert all(only({"reports": reports}, name)["messages"] == 1 for name in reports)


async def test_only_this_shop_and_this_period(
    shop: Shop,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shadow_report_service, "AT_ONCE", 2)  # Several rounds.
    await shop.failed_case()
    outside = allowed(FakeProvider(ANSWER))
    for minute in (5, 7, 9, 11, 13):
        await read_by_a_model(shop, "Thank you", minute, outside=outside)
    assert (await report(shop))["messages"] == only(await report(shop))["messages"] == 5
    assert (await report(shop, since=7, until=11))["messages"] == 2
    async with shop.sessions() as session:
        other = await shadow_reports(session, account_id="acc_other", since=at(0), until=at(99))
        assert other["messages"] == 0 and other["reports"] == {}
        with pytest.raises(ValueError, match="beginning before its end"):
            await shadow_reports(session, account_id="acc", since=at(5), until=at(5))


@pytest.mark.parametrize(
    ("words", "seen", "because", "told"),
    [
        # Marked by the rules for another reason. Only the stop of the model puts it first.
        ("I already paid", "stop_contact", "marked", True),
        ("I already paid", "payment_made", "marked", False),
        # Not marked by the rules. Only a model is why anybody was asked.
        ("Thanks", "money_debited", "marked", True),
        ("Thanks", "stop_contact", "marked", True),
        # The sample and a possible stop of the rules stand first without a model, too.
        ("Thanks", "stop_contact", "sample", False),
        ("hmm kal dekhta hoon yaar", "stop_contact", "marked", False),
        ("Thanks", "money_debited", "sample", False),
        ("STOP", "stop_contact", "marked", False),
    ],
)
async def test_an_answer_whose_place_in_the_list_told_it_stands_apart(
    shop: Shop,  # noqa: F811
    words: str,
    seen: str,
    because: str,
    told: bool,
) -> None:
    await shop.failed_case()
    claims = [{"kind": seen, "certainty": "stated", "quote": words}]
    message_id = await read_by_a_model(shop, words, 5, ANSWER | {"claims": claims})
    await decide(shop, message_id, "person", because=because)
    reader = only(await report(shop))
    assert reader["place_in_the_list_told_it"]["messages"] == int(told)
    assert reader["against_people"]["messages"] == int(not told)


async def test_a_missed_stop_fails_also_if_the_place_told_it(shop: Shop) -> None:  # noqa: F811
    """One version saw the stop and put it first. Another one missed it, and contact went on."""
    await shop.failed_case()
    words = "Thanks"
    claims = [{"kind": "stop_contact", "certainty": "stated", "quote": words}]
    message_id = await read_by_a_model(shop, words, 5, ANSWER | {"claims": claims})

    class Second(RuleReader):
        name = "second"

    await add_reading(
        shop.sessions, message_id=message_id, reader=Second(), read_at=at(7), shadow=True
    )
    await decide(shop, message_id, "stop")
    readers = (await report(shop))["reports"]["rehearsal"]["readers"]
    verdicts = {name.split("/")[0]: found["verdict"] for name, found in readers.items()}
    assert verdicts.pop("second") == "missed" and set(verdicts.values()) == {"inconclusive"}
    for found in readers.values():
        assert found["place_in_the_list_told_it"]["messages"] == 1
        assert found["against_people"]["messages"] == 0


@pytest.mark.parametrize(
    ("words", "seen", "possible"),
    [
        # Only the shadow saw it. It was right, a person was asked, and nobody was protected.
        ("yaar again and again", True, 1),
        ("yaar again and again", False, 1),
        ("hmm kal dekhta hoon yaar", True, 0),
        ("I already paid", True, 0),
        ("STOP", True, 0),
    ],
)
async def test_seen_or_asked_is_not_protected(
    shop: Shop,  # noqa: F811
    words: str,
    seen: bool,
    possible: int,
) -> None:
    await shop.failed_case()
    claims = [{"kind": "stop_contact", "certainty": "stated", "quote": words}] if seen else []
    message_id = await read_by_a_model(shop, words, 5, ANSWER | {"claims": claims})
    await decide(shop, message_id, "stop")
    found = await report(shop)
    assert found["safety_of_the_running_product"] == {
        "stops_decided_by_a_person": 1,
        "contact_was_possible_before_the_decision": possible,
        "verdict": "missed" if possible else "inconclusive",
    }
    # The reader is judged for itself.
    missed = not seen and possible
    assert only(found)["verdict"] == ("missed" if missed else "inconclusive")


async def test_a_stop_without_a_record_and_an_ended_pause_count_for_safety(
    shop: Shop,  # noqa: F811
) -> None:
    await shop.failed_case()
    plain = await say(shop, "Thanks", 5)
    await decide(shop, plain.message_id, "stop")
    ended = await say(shop, "hmm kal dekhta hoon yaar", 6)
    async with shop.sessions.begin() as session:
        await resolve_customer_message(
            session,
            message_id=ended.message_id,
            operator_id="ravi",
            reason="Nothing to do",
            resolved_at=at(50),
        )
    await decide(shop, ended.message_id, "stop")
    found = await report(shop)
    assert found["reports"] == {} and found["stops_left_out"] == 2
    assert found["safety_of_the_running_product"]["contact_was_possible_before_the_decision"] == 2


@pytest.mark.parametrize(
    ("steps", "possible"),
    [
        # It has not answered yet, and contact waits for it.
        ((), 0),
        ((NOT_JSON,), 0),
        ((STOP_IN_THANKS,), 0),
        # It let contact go on, like the rules.
        ((ANSWER,), 1),
    ],
)
async def test_a_model_with_an_effect_protects_also_while_it_reads_and_without_an_answer(
    shop: Shop,  # noqa: F811
    steps: tuple[object, ...],
    possible: int,
) -> None:
    await shop.failed_case()
    outside = assisting(FakeProvider(*steps))
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, "Thanks", 5, ai=True)).message_id
    if steps:
        await work(shop, outside, 6)
    await decide(shop, message_id, "stop")
    safety = (await report(shop))["safety_of_the_running_product"]
    assert safety["contact_was_possible_before_the_decision"] == possible


async def test_a_reading_that_was_given_up_still_held_contact(shop: Shop) -> None:  # noqa: F811
    """No reading is stored then, only the reason why the message waits."""
    await shop.failed_case()
    outside = assisting(FakeProvider(ANSWER))
    await choose(shop, outside, AIMode.ASSIST)
    message_id = (await say(shop, "Thanks", 5, ai=True)).message_id
    assert await work(shop, outside, 90) is JobResult.FELL_BACK
    await decide(shop, message_id, "stop")
    found = await report(shop)
    assert found["messages_left_out"]["no_reading_of_a_model"] == 1
    safety = found["safety_of_the_running_product"]
    assert safety["contact_was_possible_before_the_decision"] == 0
