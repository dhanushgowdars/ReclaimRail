"""From stored rows to the records of the report (P5). Counts and closed words, no customer words.

The caller reads the tables. This file only puts one message together and refuses what does not
belong together, so a gap in the data never looks like an answer.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.domain.purchase_investigation.link_records import LinkRow
from app.domain.purchase_investigation.message_step import Step
from app.evaluation.messages.shadow_report import (
    Asked,
    Evidence,
    Opinion,
    PersonsDecision,
    ShadowRecord,
)

NOT_TIED = "not_tied_to_payments"


@dataclass(frozen=True, slots=True)
class FirstDecision:
    """Number 1 of ``message_decisions``. A later correction is no independent measure."""

    payment_answer: str
    payment_id: str | None
    step: Step
    saw_the_model_first: bool
    place_told_it: bool = False


@dataclass(frozen=True, slots=True)
class ModelAnswer:
    """What the job of the shadow ended with. ``failure`` is its closed word, None if it read."""

    reader_version: str
    failure: str | None
    latency_ms: int | None
    tokens: int | None


@dataclass(frozen=True, slots=True)
class StoredMessage:
    message_id: str
    # The purchase after joining, so that two messages about one purchase stay together.
    purchase_id: str
    received_on: date
    language: str
    asked: Asked
    decision: FirstDecision | None


def opinion_from(rows: Sequence[LinkRow]) -> Opinion:
    """The rows of one reading. Two claims about two payments name no single one."""
    numbers = sorted(row.claim_number for row in rows)
    if not rows or numbers not in ([0], list(range(1, len(rows) + 1))):
        raise ValueError("These are not all rows of one reading")
    if len({(row.step, row.links_version, row.facts_as_of) for row in rows}) != 1:
        raise ValueError("These rows belong to different readings")
    named = {row.payment_ids[0] for row in rows if len(row.payment_ids) == 1}
    return Opinion(payment=named.pop() if len(named) == 1 else None, step=rows[0].step)


def _persons(decision: FirstDecision) -> PersonsDecision:
    if (decision.payment_answer == "one") != (decision.payment_id is not None):
        raise ValueError("A payment is named if and only if the person meant exactly one")
    return PersonsDecision(
        payment=decision.payment_id,
        step=decision.step,
        saw_the_model_first=decision.saw_the_model_first,
        place_told_it=decision.place_told_it,
    )


def shadow_record(
    message: StoredMessage,
    *,
    evidence: Evidence,
    rules: Sequence[LinkRow],
    model: Sequence[LinkRow],
    answer: ModelAnswer,
) -> ShadowRecord:
    """``rules`` and ``model`` are the rows of the two readings of this message.

    A model that read, but whose reading was not tied, has no opinion. It counts as no usable
    answer and never as "no payment".
    """
    if {row.links_version for row in rules} != {row.links_version for row in model} and model:
        raise ValueError("Both readings are tied by the same rules")
    if answer.failure is not None and model:
        raise ValueError("A reading that failed has no links")
    return ShadowRecord(
        message_id=message.message_id,
        purchase_id=message.purchase_id,
        received_on=message.received_on,
        language=message.language,
        evidence=evidence,
        reader_version=answer.reader_version,
        rules=opinion_from(rules),
        model=opinion_from(model) if model else None,
        failure=None if model else (answer.failure or NOT_TIED),
        latency_ms=answer.latency_ms,
        tokens=answer.tokens,
        asked=message.asked,
        person=_persons(message.decision) if message.decision is not None else None,
    )
