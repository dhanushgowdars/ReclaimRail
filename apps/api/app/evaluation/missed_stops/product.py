"""What the running product knows about missed stops: at least so many, never the true share.

A stop that the rules did not end is counted here only when a reading without effect noticed it and
a person confirmed it. One that nobody noticed leaves no trace. ``visible`` says how many messages
had such a reading at all. As in the plan, "missed" is only where the rules let contact go on.
"Waited" is about the purchase of the message. Whether the same person was written to about another
purchase meanwhile is not counted here (T-123), and neither is a message over the daily limit, which
was refused and never stored.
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
from app.domain.customer_messages.claims import PauseKind, ReviewReason, pause_kind
from app.evaluation.guard.pairs import counted
from app.evaluation.missed_stops.hearing import Heard
from app.services.blind_messages import blind
from app.services.noticed_stop_service import list_noticed_stops

# More than this is not listed. The report then says that its counts are too small.
MOST_OPEN: Final = 10_000


def _held(reasons: set[str]) -> Heard:
    kind = pause_kind(contact_stopped=False, review=frozenset(map(ReviewReason, reasons)))
    if kind is None:
        return Heard.GOES_ON
    return (
        Heard.WAITS_NOT_UNDERSTOOD if kind is PauseKind.LANGUAGE_ONLY else Heard.WAITS_FOR_A_PERSON
    )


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
        message_id: (purchase_id, stopped, _held(set(reasons) - set(by_a_model)))
        for message_id, purchase_id, stopped, reasons, by_a_model in await session.execute(
            select(
                CustomerMessage.id,
                CustomerMessage.purchase_id,
                CustomerMessage.contact_stopped,
                CustomerMessage.review_reasons,
                CustomerMessage.ai_review_reasons,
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
    # What a model saw in these is shown, and counted, after a person has decided.
    waiting = set(await session.scalars(select(CustomerMessage.id).where(*of_the_time, blind())))
    languages: dict[UUID, str] = {}
    read_by_a_model: set[UUID] = set()
    for message_id, reader, outcome, spoken in await session.execute(
        select(
            CustomerMessageReading.message_id,
            CustomerMessageReading.reader,
            CustomerMessageReading.outcome,
            CustomerMessageReading.languages,
        )
        .join(CustomerMessage, CustomerMessage.id == CustomerMessageReading.message_id)
        .where(*of_the_time)
    ):
        if reader == RuleReader.name:
            languages[message_id] = "+".join(sorted(spoken)) or "not_known"
        elif outcome != "failed" and message_id not in waiting:
            read_by_a_model.add(message_id)

    def part(ids: Sequence[UUID]) -> dict[str, Any]:
        said = Counter(reviews[i].decision for i in ids if i in reviews)
        confirmed = [i for i in ids if i in reviews and reviews[i].decision == "stop"]
        meanwhile = Counter(messages[i][2] for i in confirmed)
        # A confirmed stop is marked on the message as well, so it is taken out here.
        by_rules = sum(messages[i][1] and i not in reviews for i in ids)
        return {
            "messages": len(ids),
            "visible": sum(i in read_by_a_model for i in ids),
            "contact_ended_by_the_rules": by_rules,
            "not_ended_and_confirmed_by_a_person": len(confirmed),
            # What the rules did with these until the person decided.
            "of_those_contact_went_on": meanwhile[Heard.GOES_ON],
            "of_those_waited_because_not_understood": meanwhile[Heard.WAITS_NOT_UNDERSTOOD],
            "of_those_waited_for_another_reason": meanwhile[Heard.WAITS_FOR_A_PERSON],
            "noticed_wrongly": said["no_stop"],
            "noticed_and_not_decided": sum(i in open_set for i in ids),
            "counted_after_a_person_decides": sum(i in waiting for i in ids),
            "purchases_with_such_a_stop": len({messages[i][0] for i in confirmed}),
            # Only of the stops that somebody saw. With the unseen ones the shares can be larger
            # or smaller. The counts can only be larger.
            "not_ended_of_those_seen": counted(len(confirmed), len(confirmed) + by_rules),
            "missed_of_those_seen": counted(meanwhile[Heard.GOES_ON], len(confirmed) + by_rules),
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
