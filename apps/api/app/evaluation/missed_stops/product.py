"""What the running product knows about missed stops: a lower bound, never the share.

It can only count a stop that the rules missed when a reading without effect noticed it and a
person looked. A stop that neither noticed leaves no trace here. ``visible`` says how many messages
had such a reading at all.
"""

from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import CustomerMessage, CustomerMessageReading
from app.db.models.payment_promise import NoticedStopReview
from app.domain.customer_messages.baseline import RuleReader
from app.evaluation.missed_stops.measure import counted
from app.services.noticed_stop_service import list_noticed_stops

# More than this is not listed. The report then says that its counts are too small.
MOST_OPEN: Final = 10_000


async def count_in_product(
    session: AsyncSession, *, account_id: str, since: datetime, until: datetime
) -> dict[str, Any]:
    """One shop and one time. Read only, and without words or names."""
    of_the_time = (
        CustomerMessage.account_id == account_id,
        CustomerMessage.received_at >= since,
        CustomerMessage.received_at < until,
    )
    messages = {
        message_id: (purchase_id, stopped)
        for message_id, purchase_id, stopped in await session.execute(
            select(
                CustomerMessage.id, CustomerMessage.purchase_id, CustomerMessage.contact_stopped
            ).where(*of_the_time)
        )
    }
    reviews = {
        review.message_id: review
        for review in await session.scalars(
            select(NoticedStopReview)
            .join(CustomerMessage, CustomerMessage.id == NoticedStopReview.message_id)
            .where(*of_the_time)
        )
    }
    noticed = await list_noticed_stops(session, open_only=True, now=until, limit=MOST_OPEN)
    open_ids = [item.message_id for item in noticed if item.message_id in messages]
    languages: dict[UUID, str] = {}
    read_by_a_model: set[UUID] = set()
    for message_id, reader, shadow, outcome, spoken in await session.execute(
        select(
            CustomerMessageReading.message_id,
            CustomerMessageReading.reader,
            CustomerMessageReading.shadow,
            CustomerMessageReading.outcome,
            CustomerMessageReading.languages,
        )
        .join(CustomerMessage, CustomerMessage.id == CustomerMessageReading.message_id)
        .where(*of_the_time)
    ):
        if shadow and outcome != "failed":
            read_by_a_model.add(message_id)
        elif not shadow and reader == RuleReader.name:
            languages[message_id] = "+".join(sorted(spoken)) or "not_known"

    def part(ids: Sequence[UUID]) -> dict[str, Any]:
        said = Counter(reviews[i].decision for i in ids if i in reviews)
        # A confirmed stop is marked on the message as well, so it is taken out here.
        by_rules = sum(messages[i][1] and i not in reviews for i in ids)
        return {
            "messages": len(ids),
            "visible": sum(i in read_by_a_model for i in ids),
            "contact_ended_by_the_rules": by_rules,
            "missed_and_confirmed_by_a_person": said["stop"],
            "noticed_wrongly": said["no_stop"],
            "noticed_and_not_decided": sum(i in open_set for i in ids),
            "purchases_with_a_missed_stop": len(
                {messages[i][0] for i in ids if i in reviews and reviews[i].decision == "stop"}
            ),
            # Of the stops that anybody saw. The true share can only be larger.
            "missed_at_least": counted(said["stop"], said["stop"] + by_rules),
        }

    open_set = set(open_ids)
    names = {i: languages.get(i, "not_known") for i in messages}
    return {
        "kind_of_evidence": "records of the running product",
        "since": since.isoformat(),
        "until": until.isoformat(),
        "all": part(list(messages)),
        "by_language_that_the_rules_saw": {
            name: part([i for i in messages if names[i] == name])
            for name in sorted(set(names.values()))
        },
        "seen_by": dict(
            sorted(Counter(reader for item in reviews.values() for reader in item.seen_by).items())
        ),
        "complete": len(noticed) < MOST_OPEN,
        "cannot_see": "stops that neither the rules nor a reading noticed",
    }
