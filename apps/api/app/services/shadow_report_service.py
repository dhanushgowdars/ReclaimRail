"""The report of the shadow from the stored rows (P5, AR-17). It only reads, and decides nothing.

One shop and one period. Kinds of evidence are never mixed: each gets a report of its own. Every
message of the period is in a record or is counted as left out, with the reason.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.customer_message import (
    CustomerMessage,
    CustomerMessageAIJob,
    CustomerMessageReading,
)
from app.db.models.message_shadow import MessageDecision, MessagePaymentLink, MessageReviewRequest
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.domain.customer_messages.baseline import RuleReader
from app.domain.customer_messages.claims import ClaimKind, ReviewReason, pause_kind
from app.domain.purchase_investigation.claim_links import Doubt, Fits, Money, Why
from app.domain.purchase_investigation.link_records import LINKS_VERSION, LinkRow
from app.domain.purchase_investigation.message_step import Step
from app.evaluation.messages.shadow_records import (
    FirstDecision,
    ModelAnswer,
    StoredMessage,
    shadow_record,
)
from app.evaluation.messages.shadow_report import (
    RULES,
    Asked,
    Evidence,
    LeftOut,
    ShadowRecord,
    Verdict,
    shadow_report,
)
from app.integrations.recorded_answers import RECORDED_PROVIDER
from app.services.contact_permission_service import MAY_BE_A_STOP

# Only these are a real model. An unknown name, such as a stand-in of a test, is a rehearsal.
REAL_PROVIDERS: Final = frozenset({"groq", "gemini", "mistral"})
_CLOSED_WORD: Final = re.compile(r"[a-z0-9_:]{1,80}")
# Messages that are read at once. The rows of one message are never split.
AT_ONCE: Final = 500


def _evidence(reading: CustomerMessageReading) -> Evidence:
    provider = (reading.receipt or {}).get("provider")
    if provider == RECORDED_PROVIDER:
        return Evidence.SAVED_ANSWERS
    return Evidence.REAL_MODEL if provider in REAL_PROVIDERS else Evidence.REHEARSAL


def _number(receipt: Mapping[str, object] | None, name: str) -> int | None:
    value = (receipt or {}).get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _answer(reading: CustomerMessageReading) -> ModelAnswer:
    receipt = reading.receipt
    used = [_number(receipt, name) for name in ("input_tokens", "output_tokens")]
    known = [item for item in used if item is not None]
    complete = (receipt or {}).get("usage_complete") is True and len(known) == len(used)
    failure = None
    if reading.outcome == "failed":
        # Never words of a provider: what is no closed word gets one.
        reason = reading.reason or ""
        failure = reason if _CLOSED_WORD.fullmatch(reason) else "another_reason"
    return ModelAnswer(
        reader_version=f"{reading.reader}/{reading.reader_version}",
        failure=failure,
        latency_ms=_number(receipt, "latency_ms"),
        tokens=sum(known) if complete else None,
    )


def _row(row: MessagePaymentLink) -> LinkRow:
    return LinkRow(
        claim_number=row.claim_number,
        claim_kind=ClaimKind(row.claim_kind) if row.claim_kind is not None else None,
        said_way=row.said_way,
        fits=Fits(row.fits),
        why=Why(row.why),
        doubts=tuple(Doubt(item) for item in row.doubts),
        payment_ids=tuple(row.payment_ids),
        money=Money(row.money) if row.money is not None else None,
        step=Step(row.step),
        facts_as_of=row.facts_as_of,
        links_version=row.links_version,
    )


def _language(readings: Iterable[CustomerMessageReading]) -> str:
    """As the rules found it, so a model never chooses the group in which it is judged."""
    for reading in readings:
        if reading.reader == RuleReader.name and reading.languages:
            return "+".join(sorted(item.lower().replace("-", "_") for item in reading.languages))
    return "not_known"


def _influenced(
    message: CustomerMessage,
    request: MessageReviewRequest,
    rules: Sequence[LinkRow] | None,
    models: Sequence[CustomerMessageReading],
    job: CustomerMessageAIJob | None,
    decided_at: datetime,
) -> bool:
    """Can a model have changed that this was asked, where it stood, or what the person saw?

    False only if the stored rows show that it did not. To be drawn by chance is not enough: a
    question that came with the reading of a model is there because of what it found or did not.
    """
    asked_with_the_arrival = request.asked_at == message.received_at and not any(
        item.read_at <= request.asked_at for item in models
    )
    if not asked_with_the_arrival:
        return True
    if (
        # People see that contact waits for a model, that it gave no answer, and what it added.
        (job is not None and job.holds_contact)
        or message.ai_review_reasons
        or any(not item.shadow for item in models)
    ):
        return True
    if (
        request.because == Asked.SAMPLE.value
        or (rules and rules[0].step is Step.STOP)
        or set(message.review_reasons) & set(MAY_BE_A_STOP)
    ):
        # Its place is fixed on arrival, whatever a model sees.
        return False
    # Only a stop that a model saw moves it up. So both places tell what the model read, and to
    # leave out only the upper one would keep just those in which the model saw no stop.
    return any(item.read_at <= decided_at for item in models)


def _contact_was_possible(
    message: CustomerMessage,
    readings: Sequence[CustomerMessageReading],
    job: CustomerMessageAIJob | None,
    decided_at: datetime,
) -> bool:
    """Did nothing about this message hold contact until the person decided?

    What really happened, and not what a reader in the shadow would have done: its reading and the
    question to a person hold nothing.
    """
    reasons = set(message.review_reasons)
    stop_of_the_rules = ReviewReason.UNSURE_STOP.value not in reasons and any(
        claim.get("kind") == ClaimKind.STOP_CONTACT.value
        for item in readings
        if item.reader == RuleReader.name
        for claim in item.claims
    )
    if stop_of_the_rules:
        return False
    waited = job is not None and job.holds_contact
    ended = job is not None and job.finished_at is not None and job.finished_at <= decided_at
    if waited and not ended:
        # Contact waits for the answer of a model in "assist".
        return False
    if not (waited and ended) and not any(
        item.reader != RuleReader.name and item.read_at <= decided_at for item in readings
    ):
        # A model in "assist" added these only afterwards. Without an answer no reading is stored.
        reasons -= set(message.ai_review_reasons)
    if message.resolved_at is not None and message.resolved_at < decided_at:
        # Somebody had ended the pause before.
        return True
    return pause_kind(contact_stopped=False, review=map(ReviewReason, reasons)) is None


class _Found:
    def __init__(self) -> None:
        # Every stop of a person, also of messages without a record.
        self.stops = 0
        self.stops_with_contact_possible = 0
        self.records: dict[Evidence, list[ShadowRecord]] = defaultdict(list)
        self.left_out: Counter[LeftOut] = Counter()
        self.stops_left_out = 0

    def leave_out(self, why: LeftOut, decision: FirstDecision | None) -> None:
        self.left_out[why] += 1
        self.stops_left_out += decision is not None and decision.step is Step.STOP


async def _add(session: AsyncSession, found: _Found, messages: Sequence[Any]) -> None:
    ids = [message.id for message, *_ in messages]
    readings: dict[UUID, list[CustomerMessageReading]] = defaultdict(list)
    for reading in await session.scalars(
        select(CustomerMessageReading)
        .where(CustomerMessageReading.message_id.in_(ids))
        .order_by(CustomerMessageReading.read_at, CustomerMessageReading.id)
    ):
        readings[reading.message_id].append(reading)
    jobs = {
        job.message_id: job
        for job in await session.scalars(
            select(CustomerMessageAIJob).where(CustomerMessageAIJob.message_id.in_(ids))
        )
    }
    links: dict[tuple[UUID, str, str], list[LinkRow]] = defaultdict(list)
    for row in await session.scalars(
        select(MessagePaymentLink)
        # Rows of older rules are another measure and are never mixed in.
        .where(
            MessagePaymentLink.message_id.in_(ids),
            MessagePaymentLink.links_version == LINKS_VERSION,
        )
        .order_by(MessagePaymentLink.claim_number)
    ):
        links[row.message_id, row.reader, row.reader_version].append(_row(row))

    for message, root_id, had_a_case, request, decided in messages:
        rules = links.get((message.id, RuleReader.name, RuleReader.version))
        models = [item for item in readings[message.id] if item.reader != RuleReader.name]
        decision = (
            FirstDecision(
                payment_answer=decided.payment_answer,
                payment_id=decided.payment_id,
                step=Step(decided.step),
                saw_the_model_first=decided.saw_the_model_first,
                influenced=_influenced(
                    message, request, rules, models, jobs.get(message.id), decided.decided_at
                ),
            )
            if decided is not None
            else None
        )
        if decision is not None and decision.step is Step.STOP:
            found.stops += 1
            found.stops_with_contact_possible += _contact_was_possible(
                message, readings[message.id], jobs.get(message.id), decided.decided_at
            )
        if rules is None:
            why = LeftOut.RULES_NOT_TIED if had_a_case else LeftOut.PURCHASE_WITHOUT_A_CASE
            found.leave_out(why, decision)
            continue
        if not models:
            found.leave_out(LeftOut.NO_READING_OF_A_MODEL, decision)
            continue
        stored = StoredMessage(
            message_id=str(message.id),
            purchase_id=str(root_id),
            received_on=message.received_at.date(),
            language=_language(readings[message.id]),
            asked=Asked(request.because) if request is not None else Asked.NOT_ASKED,
            decision=decision,
        )
        for reading in models:
            evidence = _evidence(reading)
            found.records[evidence].append(
                shadow_record(
                    stored,
                    evidence=evidence,
                    rules=rules,
                    model=links.get((message.id, reading.reader, reading.reader_version), []),
                    answer=_answer(reading),
                )
            )


async def shadow_reports(
    session: AsyncSession, *, account_id: str, since: datetime, until: datetime
) -> dict[str, Any]:
    """``since`` counts, ``until`` does not. The session should see one state of the database."""
    if since.tzinfo is None or until.tzinfo is None or since >= until:
        raise ValueError("A period has a beginning before its end, both with a time zone")
    found, last = _Found(), None
    root = func.coalesce(Purchase.joined_into_id, Purchase.id)
    member = aliased(Purchase)
    # When the message came. A case that was opened later could not be tied to it.
    had_a_case: ColumnElement[bool] = (
        select(RecoveryCase.id)
        .join(member, member.id == RecoveryCase.purchase_id)
        .where(
            func.coalesce(member.joined_into_id, member.id) == root,
            RecoveryCase.opened_at <= CustomerMessage.received_at,
        )
        .exists()
    )
    total = 0
    while True:
        query = (
            select(CustomerMessage, root, had_a_case, MessageReviewRequest, MessageDecision)
            .join(Purchase, Purchase.id == CustomerMessage.purchase_id)
            .outerjoin(MessageReviewRequest, MessageReviewRequest.message_id == CustomerMessage.id)
            .outerjoin(
                MessageDecision,
                (MessageDecision.message_id == CustomerMessage.id) & (MessageDecision.number == 1),
            )
            .where(
                CustomerMessage.account_id == account_id,
                CustomerMessage.received_at >= since,
                CustomerMessage.received_at < until,
            )
            .order_by(CustomerMessage.id)
            .limit(AT_ONCE)
        )
        if last is not None:
            query = query.where(CustomerMessage.id > last)
        messages = (await session.execute(query)).all()
        if not messages:
            break
        await _add(session, found, messages)
        total, last = total + len(messages), messages[-1][0].id
    return {
        "account_id": account_id,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "links_version": LINKS_VERSION,
        "messages": total,
        "messages_left_out": {reason.value: found.left_out[reason] for reason in LeftOut},
        "stops_left_out": found.stops_left_out,
        # The product as it ran. A reader in the shadow can be right about a stop and have
        # protected nobody, so this is no part of its result and is never hidden by it.
        "safety_of_the_running_product": {
            "stops_decided_by_a_person": found.stops,
            "contact_was_possible_before_the_decision": found.stops_with_contact_possible,
            "verdict": (
                Verdict.MISSED
                if found.stops_with_contact_possible
                else Verdict.MET
                if found.stops >= RULES["stops_decided_by_a_person"]
                else Verdict.INCONCLUSIVE
            ).value,
        },
        "reports": {
            kind.value: shadow_report(
                found.records[kind], left_out=found.left_out, stops_left_out=found.stops_left_out
            )
            for kind in Evidence
            if kind in found.records
        },
    }
