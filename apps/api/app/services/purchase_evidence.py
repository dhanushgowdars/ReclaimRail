"""Loads what we have stored about the purchase of one recovery case. Read only.

One purchase, one shop. If a record of another shop is attached to the purchase, nothing is
returned at all. Nothing is asked of Razorpay here, and nothing is locked or changed.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.customer_message import CustomerMessage, CustomerMessageReading
from app.db.models.incident import RevenueIncident
from app.db.models.order_registration import OrderRegistration, OrderRegistrationEvent
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import (
    PaymentEvidenceRecord,
    PaymentTruthReconciliationState,
    PaymentTruthSnapshotRecord,
)
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryCase,
)
from app.domain.customer_messages.baseline import RuleReader
from app.domain.customer_messages.claims import ClaimKind
from app.domain.incidents.downtime import Match
from app.domain.incidents.lifecycle import counts_until
from app.domain.payments import FailurePolicy, PaymentState
from app.domain.purchase_investigation.facts import (
    ActionRecord,
    ApprovalRecord,
    ContactRecord,
    ForeignEvidenceError,
    IncidentRecord,
    LedgerItem,
    OrderRecord,
    PaymentRecord,
    PolicyAnswer,
    PurchaseFacts,
    SourcedIncidentRecord,
    StatementRecord,
)
from app.domain.recovery import (
    DEFAULT_RECOVERY_POLICY,
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryChannel,
    evaluate_recovery_proposal,
)
from app.domain.recovery.contracts import PaymentTruthState
from app.services.order_registration_facts import load_registered_orders
from app.services.payment_outage_notices import load_payment_notices
from app.services.purchase_service import purchase_is_paid_twice, purchase_join_pending
from app.services.recovery_approval_service import approval_refusal, load_approval_facts
from app.services.recovery_incident_context import (
    ACTIVE_INCIDENT_STATUSES,
    incident_concerns,
    load_active_recovery_incident_context,
    load_rail,
)
from app.services.recovery_limits import (
    build_recovery_case_snapshot,
    load_purchase_recovery_limits,
)

# Enough for a real purchase. Above it the facts say so and the investigation does not run.
MAXIMUM_PAYMENTS = 200
MAXIMUM_INCIDENTS = 20
CHECK_NAMES = {
    "checks_complete": "finished",
    "undecided_after_checks": "undecided",
    "answer_not_stored": "not_stored",
    "controlled_synthetic": "controlled_synthetic",
}
_WAITING_ACTIONS = frozenset(
    {
        RecoveryActionStatus.ALLOWED.value,
        RecoveryActionStatus.APPROVAL_REQUIRED.value,
        RecoveryActionStatus.SCHEDULED.value,
    },
)


class PurchaseTooLargeError(RuntimeError):
    pass


def _checks(control: PaymentTruthReconciliationState | None) -> str | None:
    if control is None:
        return None
    if control.exhausted_at is not None:
        if control.blocked_reason == "retry_budget_exhausted":
            return "retrying" if control.next_retry_at is not None else "undecided"
        return CHECK_NAMES.get(control.blocked_reason or "", "active")
    return "retrying" if control.consecutive_failures else "active"


def _is_stored_in_part(control: PaymentTruthReconciliationState) -> bool:
    """Razorpay answered the last question, and a part of its answer could not be stored."""
    return control.attempt_count > 0 and control.consecutive_failures == 0


async def _payments(
    session: AsyncSession,
    *,
    purchase_ids: Sequence[UUID],
    case_attempt: PaymentAttempt | None,
    account_id: str | None,
    link_orders: set[str],
    policy: FailurePolicy,
    as_of: datetime,
) -> tuple[PaymentRecord, ...]:
    attempts = tuple(
        await session.scalars(
            select(PaymentAttempt)
            .where(
                or_(
                    PaymentAttempt.purchase_id.in_(purchase_ids),
                    *([PaymentAttempt.id == case_attempt.id] if case_attempt is not None else []),
                ),
            )
            .order_by(PaymentAttempt.payment_created_at, PaymentAttempt.provider_payment_id)
            .limit(MAXIMUM_PAYMENTS + 1),
        ),
    )
    if len(attempts) > MAXIMUM_PAYMENTS:
        raise PurchaseTooLargeError("The purchase has more payments than can be investigated")
    if any(attempt.account_id not in {None, account_id} for attempt in attempts):
        raise ForeignEvidenceError("A payment of another shop is attached to this purchase")
    ids = [attempt.id for attempt in attempts]
    ledger: dict[UUID, list[LedgerItem]] = defaultdict(list)
    for item in await session.scalars(
        select(PaymentEvidenceRecord)
        .where(
            PaymentEvidenceRecord.payment_attempt_id.in_(ids),
            PaymentEvidenceRecord.observed_at <= as_of,
        )
        .order_by(PaymentEvidenceRecord.observed_at.desc(), PaymentEvidenceRecord.id),
    ):
        ledger[item.payment_attempt_id].append(
            LedgerItem(
                evidence_id=str(item.id),
                source=item.source,
                fact=item.fact_name,
                value=item.fact_value,
                observed_at=item.observed_at,
                event_at=item.event_at,
                fresh_until=item.fresh_until,
                verified=item.verified,
                signature_verified=item.signature_verified,
                reliability=item.reliability,
                unavailable_reason=item.unavailable_reason,
            ),
        )
    truths = {
        item.payment_attempt_id: item
        for item in await session.scalars(
            select(PaymentTruthSnapshotRecord)
            .where(
                PaymentTruthSnapshotRecord.payment_attempt_id.in_(ids),
                PaymentTruthSnapshotRecord.resolved_at <= as_of,
            )
            .order_by(
                PaymentTruthSnapshotRecord.payment_attempt_id,
                PaymentTruthSnapshotRecord.version.desc(),
            )
            .distinct(PaymentTruthSnapshotRecord.payment_attempt_id),
        )
    }
    controls = {
        item.payment_attempt_id: item
        for item in await session.scalars(
            select(PaymentTruthReconciliationState).where(
                PaymentTruthReconciliationState.payment_attempt_id.in_(ids),
            ),
        )
    }
    records = []
    for attempt in attempts:
        items, truth = tuple(ledger[attempt.id]), truths.get(attempt.id)
        stored = {item.evidence_id for item in items if item.verified}
        answered = [
            item.observed_at for item in items if item.verified and item.unavailable_reason is None
        ]
        control = controls.get(attempt.id)
        if control is not None and control.last_success_at is not None:
            answered.append(min(control.last_success_at, as_of))
        if control is not None and _is_stored_in_part(control):
            # The part that is missing may be another payment that succeeded, so what was stored of
            # this answer makes nothing fresh.
            whole = control.last_success_at
            answered = [] if whole is None else [min(whole, as_of)]
        records.append(
            PaymentRecord(
                payment_id=attempt.provider_payment_id,
                order_id=attempt.provider_order_id,
                state=PaymentState(attempt.current_state),
                state_version=attempt.state_version,
                truth=PaymentTruthState(truth.state) if truth is not None else None,
                truth_id=f"truth:{truth.id}" if truth is not None else None,
                truth_version=truth.version if truth is not None else None,
                truth_evidence_ids=(
                    tuple(ref for ref in truth.evidence_refs if ref in stored)
                    if truth is not None
                    else ()
                ),
                conflict_codes=tuple(truth.conflict_codes) if truth is not None else (),
                amount_minor=attempt.amount_minor,
                currency=attempt.currency,
                refunded_minor=attempt.amount_refunded_minor,
                method=attempt.method,
                failure=(
                    policy.classify(
                        error_code=attempt.error_code,
                        error_reason=attempt.error_reason,
                        error_source=attempt.error_source,
                        method=attempt.method,
                    )
                    if attempt.current_state == PaymentState.FAILED.value
                    else None
                ),
                late_authorization=attempt.late_authorization_detected_at is not None,
                created_at=attempt.payment_created_at,
                last_verified_at=max(answered, default=None),
                checks=_checks(control),
                opened_case=case_attempt is not None and attempt.id == case_attempt.id,
                made_on_recovery_link=(
                    attempt.recovery_action_id is not None
                    or attempt.provider_order_id in link_orders
                ),
                ledger=items,
            ),
        )
    return tuple(records)


async def _orders(
    session: AsyncSession,
    *,
    purchase_id: UUID | None,
    purchases: Sequence[Purchase],
    payments: Sequence[PaymentRecord],
    link_orders: set[str],
) -> tuple[OrderRecord, ...]:
    tried: dict[str, list[str]] = defaultdict(list)
    for payment in payments:
        if payment.order_id is not None:
            tried[payment.order_id].append(payment.payment_id)
    sources: dict[str, set[str]] = defaultdict(set)
    for order_id in tried:
        sources[order_id].add("payment_seen")
    for order_id in link_orders:
        sources[order_id].add("recovery_link")
    for row in purchases:
        if row.reference_type == "order":
            sources[row.provider_reference].add("shop_order")
    reports = (
        await load_registered_orders(session, purchase_id=purchase_id)
        if purchase_id is not None
        else ()
    )
    details = {
        item.id: (item, length)
        for item, length in (
            await session.execute(
                select(OrderRegistration, func.count(OrderRegistrationEvent.sequence_number))
                .outerjoin(
                    OrderRegistrationEvent,
                    OrderRegistrationEvent.registration_id == OrderRegistration.id,
                )
                .where(OrderRegistration.id.in_([report.registration_id for report in reports]))
                .group_by(OrderRegistration.id),
            )
        ).tuples()
    }
    records: dict[str, OrderRecord] = {}
    for report in reports:
        details_row, length = details[report.registration_id]
        order_id = report.provider_order_id
        records[order_id] = OrderRecord(
            order_id=order_id,
            known_from=tuple(sorted(sources[order_id] | {"registered"})),
            payment_ids=tuple(tried.get(order_id, ())),
            registration=report.status,
            history_length=length,
            open=report.open,
            needs_person=report.needs_person,
            review_reason=report.review_reason,
            check_problem=report.check_problem,
            amount_minor=details_row.amount_minor,
            currency=details_row.currency,
            registered_at=report.registered_at,
            verified_at=report.verified_at,
            payments_checked_at=report.payments_checked_at,
        )
    for order_id, known_from in sources.items():
        records.setdefault(
            order_id,
            OrderRecord(
                order_id=order_id,
                known_from=tuple(sorted(known_from)),
                payment_ids=tuple(tried.get(order_id, ())),
            ),
        )
    return tuple(records[order_id] for order_id in sorted(records))


async def _statements(
    session: AsyncSession,
    *,
    purchase_ids: Sequence[UUID],
    account_id: str | None,
    as_of: datetime,
    read_by_ai: bool = False,
) -> tuple[StatementRecord, ...]:
    """The claims that our own rules found and acted on. A model's reading is never mixed in."""
    rows = await session.execute(
        select(CustomerMessage, CustomerMessageReading)
        .join(CustomerMessageReading, CustomerMessageReading.message_id == CustomerMessage.id)
        .where(
            CustomerMessage.purchase_id.in_(purchase_ids),
            CustomerMessage.received_at <= as_of,
            (CustomerMessageReading.reader != RuleReader.name).is_(read_by_ai),
        )
        .order_by(CustomerMessage.sent_at, CustomerMessage.id),
    )
    records = []
    for message, reading in rows.tuples():
        if message.account_id != account_id:
            raise ForeignEvidenceError("A message to another shop is attached to this purchase")
        for number, claim in enumerate(reading.claims, start=1):
            amount, payment_id = claim.get("amount_minor"), claim.get("payment_reference")
            records.append(
                StatementRecord(
                    message_id=str(message.id),
                    number=number,
                    kind=ClaimKind(str(claim["kind"])),
                    certainty=str(claim["certainty"]),
                    amount_minor=amount if isinstance(amount, int) else None,
                    payment_id=payment_id if isinstance(payment_id, str) else None,
                    sent_at=message.sent_at,
                ),
            )
    return tuple(records)


async def load_ai_statements(
    session: AsyncSession, *, purchase_id: UUID, account_id: str | None, as_of: datetime
) -> tuple[StatementRecord, ...]:
    """What a model read in the same messages. It is not a fact. In "assist" it may have added care.

    It is never part of ``PurchaseFacts``. A caller that shows it has to say where it comes from.
    """
    purchases = await session.scalars(
        select(Purchase.id).where(
            or_(Purchase.id == purchase_id, Purchase.joined_into_id == purchase_id)
        )
    )
    return await _statements(
        session,
        purchase_ids=tuple(purchases),
        account_id=account_id,
        as_of=as_of,
        read_by_ai=True,
    )


async def _incidents(
    session: AsyncSession,
    *,
    recovery_case: RecoveryCase,
    payments: Sequence[PaymentRecord],
    as_of: datetime,
) -> tuple[IncidentRecord, ...]:
    """Outages of the payment methods this purchase used, since its first payment."""
    methods = sorted(
        {payment.method.casefold() for payment in payments if payment.method is not None}
        | ({recovery_case.payment_method} if recovery_case.payment_method else set()),
    )
    rail = await load_rail(session, payment_attempt_id=recovery_case.payment_attempt_id)
    # A later try may have used another bank. Only the shop and the kind of payment are certain.
    rail = replace(rail, bank=rail.bank if len(payments) == 1 else None)
    since = min((payment.created_at for payment in payments), default=as_of)
    rows = await session.scalars(
        select(RevenueIncident)
        .where(
            RevenueIncident.currency == recovery_case.currency,
            RevenueIncident.first_detected_at <= as_of,
            RevenueIncident.current_window_end >= since,
            or_(
                RevenueIncident.id == recovery_case.source_incident_id,
                *(incident_concerns(rail, method=method) for method in methods or [""]),
            ),
        )
        .order_by(RevenueIncident.last_detected_at.desc(), RevenueIncident.id)
        .limit(MAXIMUM_INCIDENTS),
    )
    own = tuple(
        SourcedIncidentRecord(
            incident_id=str(item.id),
            scope=item.scope,
            affects=item.dimension_value,
            currency=item.currency,
            severity=item.severity,
            status=item.status,
            active=item.status in ACTIVE_INCIDENT_STATUSES
            and as_of
            <= counts_until(
                window_start=item.current_window_start,
                window_end=item.current_window_end,
                detected_at=item.last_detected_at,
            ),
            first_seen_at=item.first_detected_at,
            last_seen_at=item.last_detected_at,
            evidence_kind=item.evidence_kind,
        )
        for item in rows
    )
    if not get_settings().provider_outage_pause_enabled:
        return own
    # Only while they can hold a step back. Then the facts must show what held it.
    told = await load_payment_notices(
        session, payment_attempt_id=recovery_case.payment_attempt_id, as_of=as_of
    )
    return own + tuple(
        SourcedIncidentRecord(
            incident_id=str(item.record_id),
            scope=item.scope,
            affects=item.affects,
            currency=recovery_case.currency,
            severity=item.severity.value,
            status=item.downtime.status.value,
            active=True,
            first_seen_at=item.downtime.begins_at,
            last_seen_at=item.downtime.confirmed_at,
            evidence_kind=item.downtime.origin.value,
        )
        for item in told
        if item.match is Match.SAME_INSTRUMENT
    )


def policy_answers(snapshot: RecoveryCaseSnapshot, *, as_of: datetime) -> dict[str, PolicyAnswer]:
    """The rules that guard real actions, asked about one more action. Nothing is planned."""
    proposals = [
        RecoveryActionProposal(
            action_type=RecoveryActionType.CREATE_PAYMENT_LINK,
            reason="Explain what stops a new link",
            amount_minor=snapshot.amount_minor,
            currency=snapshot.currency,
        ),
    ]
    if snapshot.active_payment_link_id is not None:
        proposals.append(
            RecoveryActionProposal(
                action_type=RecoveryActionType.SEND_RECOVERY_MESSAGE,
                reason="Explain what stops a message",
                channel=RecoveryChannel.SMS,
            ),
        )
    answers = {}
    for proposal in proposals:
        decision = evaluate_recovery_proposal(snapshot, proposal, evaluated_at=as_of)
        answers[proposal.action_type.value] = PolicyAnswer(
            decision.outcome.value, tuple(item.value for item in decision.guardrails)
        )
    return answers


async def _approvals(
    session: AsyncSession,
    *,
    cases: Sequence[RecoveryCase],
    actions: dict[UUID, RecoveryAction],
    purchase: Purchase | None,
    snapshots: dict[UUID, RecoveryCaseSnapshot],
    as_of: datetime,
) -> tuple[ApprovalRecord, ...]:
    by_id = {item.id: item for item in cases}
    records = []
    for approval in await session.scalars(
        select(RecoveryApproval)
        .where(RecoveryApproval.recovery_case_id.in_(by_id), RecoveryApproval.requested_at <= as_of)
        .order_by(RecoveryApproval.requested_at, RecoveryApproval.id),
    ):
        action = actions[approval.recovery_action_id]
        waiting = (
            approval.status
            in {RecoveryApprovalStatus.PENDING.value, RecoveryApprovalStatus.APPROVED.value}
            and action.status in _WAITING_ACTIONS
        )
        usable = waiting and approval.status == RecoveryApprovalStatus.APPROVED.value
        reason, changes = approval.invalidation_reason, list(approval.invalidation_changes or [])
        snapshot = snapshots.get(approval.recovery_case_id)
        if waiting and (purchase is None or snapshot is None):
            usable, reason = False, "facts_not_recorded"
        elif waiting and purchase is not None and snapshot is not None:
            # The same comparison that guards the real use of an approval.
            refusal = approval_refusal(
                approval,
                current_facts=await load_approval_facts(
                    session,
                    recovery_case=by_id[approval.recovery_case_id],
                    action=action,
                    purchase=purchase,
                    snapshot=snapshot,
                ),
                evaluated_at=as_of,
            )
            if refusal is not None:
                usable, reason, changes = False, refusal[0].value, refusal[1]
        records.append(
            ApprovalRecord(
                approval_id=str(approval.id),
                action_id=str(approval.recovery_action_id),
                status=approval.status,
                version=approval.version,
                usable=usable,
                not_usable_reason=reason,
                changed_facts=tuple(str(change["fact"]) for change in changes),
                waiting=waiting,
                requested_at=approval.requested_at,
                expires_at=approval.expires_at,
            ),
        )
    return tuple(records)


async def load_purchase_group(session: AsyncSession, purchase_id: UUID) -> tuple[Purchase, ...]:
    """The purchase, and every order that was joined into it."""
    root = (
        select(func.coalesce(Purchase.joined_into_id, Purchase.id))
        .where(Purchase.id == purchase_id)
        .scalar_subquery()
    )
    return tuple(
        await session.scalars(
            select(Purchase)
            .where(or_(Purchase.id == root, Purchase.joined_into_id == root))
            .order_by(Purchase.id)
            .execution_options(populate_existing=True),
        ),
    )


async def load_facts_without_case(
    session: AsyncSession, *, purchase_id: UUID, as_of: datetime
) -> PurchaseFacts:
    """Payments, orders and statements of a purchase for which no case was opened.

    Without a case there is nothing to plan, so no rule is asked about an action.
    """
    purchases = await load_purchase_group(session, purchase_id)
    purchase = next(item for item in purchases if item.joined_into_id is None)
    if any(item.account_id not in {None, purchase.account_id} for item in purchases):
        raise ForeignEvidenceError("Orders of two shops are joined in this purchase")
    purchase_ids = [item.id for item in purchases]
    limits = await load_purchase_recovery_limits(
        session, purchase_id=purchase.id, account_id=purchase.account_id
    )
    payments = await _payments(
        session,
        purchase_ids=purchase_ids,
        case_attempt=None,
        account_id=purchase.account_id,
        link_orders=set(),
        policy=limits.failure_policy,
        as_of=as_of,
    )
    return PurchaseFacts(
        purchase_id=str(purchase.id),
        as_of=as_of,
        case_status="not_opened",
        amount_minor=purchase.amount_minor,
        currency=purchase.currency,
        marked_paid=purchase.status == PurchaseStatus.PAID.value,
        double_payment_open=await purchase_is_paid_twice(session, purchase),
        join_pending=any(purchase_join_pending(item) for item in purchases),
        payments=payments,
        orders=await _orders(
            session,
            purchase_id=purchase.id,
            purchases=purchases,
            payments=payments,
            link_orders=set(),
        ),
        statements=await _statements(
            session, purchase_ids=purchase_ids, account_id=purchase.account_id, as_of=as_of
        ),
    )


async def load_purchase_facts(
    session: AsyncSession, *, recovery_case_id: UUID, as_of: datetime
) -> PurchaseFacts:
    facts, _ = await load_purchase_state(session, recovery_case_id=recovery_case_id, as_of=as_of)
    return facts


async def load_purchase_state(
    session: AsyncSession, *, recovery_case_id: UUID, as_of: datetime
) -> tuple[PurchaseFacts, RecoveryCaseSnapshot]:
    """Every known order, payment, action, approval, statement and outage of one purchase, and
    the snapshot that the policy judges."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("The moment of the facts must be timezone-aware")
    recovery_case, attempt = (
        await session.execute(
            select(RecoveryCase, PaymentAttempt)
            .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
            .where(RecoveryCase.id == recovery_case_id)
            # The session may hold an older copy from before a wait.
            .execution_options(populate_existing=True),
        )
    ).one()
    purchase: Purchase | None = None
    purchases: tuple[Purchase, ...] = ()
    if recovery_case.purchase_id is not None:
        purchases = await load_purchase_group(session, recovery_case.purchase_id)
        purchase = next(item for item in purchases if item.joined_into_id is None)
    account_id = (purchase.account_id if purchase is not None else None) or attempt.account_id
    if any(item.account_id not in {None, account_id} for item in (*purchases, attempt)):
        raise ForeignEvidenceError("Orders of two shops are joined in this purchase")
    purchase_ids = [item.id for item in purchases]

    cases = tuple(
        await session.scalars(
            select(RecoveryCase)
            .where(
                or_(
                    RecoveryCase.id == recovery_case.id,
                    RecoveryCase.purchase_id.in_(purchase_ids),
                ),
            )
            .order_by(RecoveryCase.opened_at, RecoveryCase.id)
            .execution_options(populate_existing=True),
        ),
    )
    actions = tuple(
        await session.scalars(
            select(RecoveryAction)
            .where(RecoveryAction.recovery_case_id.in_([item.id for item in cases]))
            .order_by(RecoveryAction.created_at, RecoveryAction.id)
            .execution_options(populate_existing=True),
        ),
    )
    link_orders = {item.provider_order_id for item in actions if item.provider_order_id}
    limits = await load_purchase_recovery_limits(
        session,
        purchase_id=purchase.id if purchase is not None else None,
        account_id=account_id,
    )
    payments = await _payments(
        session,
        purchase_ids=purchase_ids,
        case_attempt=attempt,
        account_id=account_id,
        link_orders=link_orders,
        policy=limits.failure_policy,
        as_of=as_of,
    )
    incidents = await _incidents(
        session, recovery_case=recovery_case, payments=payments, as_of=as_of
    )
    # The same question that guards a real action, so that advice and action see one outage.
    outage = await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=as_of,
    )
    snapshot = build_recovery_case_snapshot(
        recovery_case,
        attempt,
        incident_severity=outage.severity if outage is not None else None,
        purchase_paid=purchase is not None and purchase.status == PurchaseStatus.PAID.value,
        limits=limits,
    )
    facts = PurchaseFacts(
        purchase_id=str(purchase.id) if purchase is not None else None,
        as_of=as_of,
        case_status=recovery_case.status,
        amount_minor=recovery_case.amount_minor,
        currency=recovery_case.currency,
        marked_paid=snapshot.purchase_paid,
        double_payment_open=purchase is not None
        and await purchase_is_paid_twice(session, purchase),
        join_pending=any(purchase_join_pending(item) for item in purchases),
        opened_by_incident=recovery_case.source_incident_id is not None,
        payments=payments,
        orders=await _orders(
            session,
            purchase_id=purchase.id if purchase is not None else None,
            purchases=purchases,
            payments=payments,
            link_orders=link_orders,
        ),
        actions=tuple(
            ActionRecord(
                action_id=str(item.id),
                case_id=str(item.recovery_case_id),
                type=item.action_type,
                status=item.status,
                policy_outcome=item.policy_outcome,
                guardrails=tuple(item.policy_guardrails),
                link_id=item.provider_action_id,
                link_status=item.provider_action_status,
                link_order_id=item.provider_order_id,
                amount_minor=item.amount_minor,
                currency=item.currency,
                may_have_reached_customer=item.delivery_started_at is not None,
                created_at=item.created_at,
                completed_at=item.completed_at,
            )
            for item in actions
        ),
        approvals=await _approvals(
            session,
            cases=cases,
            actions={item.id: item for item in actions},
            # An approval was given for the purchase its case belongs to.
            purchase=next(
                (item for item in purchases if item.id == recovery_case.purchase_id), None
            ),
            snapshots={recovery_case.id: snapshot},
            as_of=as_of,
        ),
        statements=await _statements(
            session, purchase_ids=purchase_ids, account_id=account_id, as_of=as_of
        ),
        contact=ContactRecord(
            allowed=recovery_case.customer_contact_allowed,
            asked_to_stop=limits.customer_asked_to_stop,
            message_waits_for_person=limits.customer_message_open,
            dispute_reported=limits.dispute_reported,
            messages_sent=limits.customer_message_count,
            messages_allowed=DEFAULT_RECOVERY_POLICY.maximum_customer_messages,
            last_contact_at=snapshot.last_customer_contact_at,
        ),
        incidents=incidents,
        policy=policy_answers(snapshot, as_of=as_of),
    )
    return facts, snapshot
