"""What the running product can count about missed stops, from its own records (T-84)."""

from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID

import pytest

from app.db.models.customer_message import CustomerMessageReading
from app.evaluation.missed_stops.product import count_in_product
from app.services.noticed_stop_service import review_noticed_stop
from tests.test_customer_message_integration import say
from tests.test_purchase_recovery_integration import Shop, at
from tests.test_purchase_recovery_integration import shop as shop


async def seen(shop: Shop, message_id: UUID, outcome: str, kinds: Sequence[str]) -> None:
    async with shop.sessions.begin() as session:
        session.add(
            CustomerMessageReading(
                message_id=message_id,
                reader="a-model",
                reader_version="1",
                outcome=outcome,
                reason="down" if outcome == "failed" else None,
                complete=outcome != "failed",
                languages=["english"],
                claims=[{"kind": kind} for kind in kinds],
                shadow=True,
                read_at=at(5),
            )
        )


@pytest.mark.asyncio
async def test_the_product_counts_a_lower_bound_and_says_what_it_cannot_see(shop: Shop) -> None:
    await shop.failed_case()
    ended = (await say(shop, "Please stop messaging me")).message_id
    confirmed = (await say(shop, "enough of this now", 4)).message_id
    wrong = (await say(shop, "the parcel is blue", 5)).message_id
    undecided = (await say(shop, "leave it be", 6)).message_id
    # A reading that failed and one that saw nothing. The stop in the second is seen by nobody.
    broken = (await say(shop, "hello there", 7)).message_id
    nobody_saw = (await say(shop, "bas ab bahut hua", 8)).message_id
    late = (await say(shop, "enough of this as well", 300)).message_id
    for message_id in (confirmed, wrong, undecided, late):
        await seen(shop, message_id, "read", ["stop_contact"])
    await seen(shop, ended, "read", ["stop_contact"])
    await seen(shop, broken, "failed", [])
    await seen(shop, nobody_saw, "abstained", [])
    for message_id, decision in ((confirmed, "stop"), (wrong, "no_stop"), (late, "stop")):
        async with shop.sessions.begin() as session:
            await review_noticed_stop(
                session,
                message_id=message_id,
                decision=decision,  # type: ignore[arg-type]
                operator_id="asha",
                note="I read it",
                now=at(301),
            )

    async def counted(account_id: str) -> dict[str, object]:
        async with shop.sessions() as session:
            found = await count_in_product(
                session, account_id=account_id, since=at(0), until=at(0) + timedelta(hours=1)
            )
            assert not session.new and not session.dirty
        assert "enough of this" not in str(found) and "asha" not in str(found)
        return dict(found["all"]) | {"seen_by": found["seen_by"], "complete": found["complete"]}

    found = await counted(shop.account_id)
    seen_only, missed = found.pop("not_ended_of_those_seen"), found.pop("missed_of_those_seen")
    assert found == {
        "messages": 6,
        "visible": 5,
        "contact_ended_by_the_rules": 1,
        "not_ended_and_confirmed_by_a_person": 1,
        # The rules did not understand it and held contact back. So it is not "missed".
        "of_those_contact_went_on": 0,
        "of_those_waited_because_not_understood": 1,
        "of_those_waited_for_another_reason": 0,
        "noticed_wrongly": 1,
        "noticed_and_not_decided": 1,
        "counted_after_a_person_decides": 0,
        "purchases_with_such_a_stop": 1,
        "seen_by": {"a-model/1": 2},
        "complete": True,
    }
    assert isinstance(seen_only, dict) and isinstance(missed, dict)
    assert (seen_only["count"], seen_only["of"]) == (1, 2)
    assert (missed["count"], missed["of"]) == (0, 2)
    # Another shop sees nothing of it.
    assert (await counted("acc_nobody"))["messages"] == 0
