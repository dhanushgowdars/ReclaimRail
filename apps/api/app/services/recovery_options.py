"""What the policy lets the product do for one purchase now, in the words of the learner.

The list and the second question before an action (contracts, section 37) come from here and from
nowhere else, so that the learner can never see a step that the policy refused. It reads and
answers. It plans nothing, stores nothing and allows nothing: planning, approval and execution ask
the policy themselves.

Only what the product can really carry out today is on the list: today's step, or no contact. With
the hints switched on, today's step on the original order may carry one; then the same step without
it is on the list too. A later time and the other route follow when they are built. Until then a
choice among them would be a choice that nobody carries out.
"""

from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.domain.purchase_investigation.facts import ForeignEvidenceError
from app.domain.recovery import (
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryPolicyOutcome,
    evaluate_recovery_proposal,
)
from app.domain.recovery.intervention import Intervention
from app.domain.strategy.options import NO_CONTACT, Hint, RecoveryOption, Route
from app.services.original_order_service import OriginalOrderRules, payable_original_order
from app.services.purchase_evidence import PurchaseTooLargeError, load_purchase_state
from app.services.recovery_decision_service import make_decision
from app.services.recovery_hints import hint_now


@dataclass(frozen=True, slots=True)
class PermittedOptions:
    """`allowed` is empty when the policy refuses today's step. Then nothing is chosen."""

    purchase_id: UUID
    account_id: str
    amount_minor: int
    currency: str
    fixed: RecoveryOption
    allowed: tuple[RecoveryOption, ...]
    # The answer of the policy about today's step, and why.
    policy_answer: str
    # What the product would do now. Only "suggest_recovery_link" puts today's step on the list.
    product_would: str
    guardrails: tuple[str, ...]
    # The IDs and kinds of what the customer or the shop said, never the words.
    claims: tuple[tuple[str, str], ...] = ()


async def permitted_options(
    session: AsyncSession,
    *,
    decision_id: UUID,
    now: datetime,
    original_order: OriginalOrderRules | None,
) -> PermittedOptions | None:
    """None: there is no purchase, or its records cannot be judged. Then today's behaviour holds."""
    decision = await session.get(RecoveryDecisionRecord, decision_id)
    if decision is None or decision.purchase_id is None:
        return None
    return await options_of_case(
        session,
        recovery_case_id=decision.recovery_case_id,
        purchase_id=decision.purchase_id,
        now=now,
        original_order=original_order,
    )


async def options_of_case(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    now: datetime,
    original_order: OriginalOrderRules | None,
    purchase_id: UUID | None = None,
) -> PermittedOptions | None:
    """The same before there is a decision. ``purchase_id`` is for a case that names none."""
    case = await session.get_one(RecoveryCase, recovery_case_id)
    if (purchase_id := case.purchase_id or purchase_id) is None:
        return None
    try:
        _, snapshot = await load_purchase_state(session, recovery_case_id=case.id, as_of=now)
    except (ForeignEvidenceError, PurchaseTooLargeError):
        return None
    attempt = await session.get_one(PaymentAttempt, case.payment_attempt_id)
    # An order may have been joined to another purchase since the decision.
    purchase = await session.get_one(Purchase, purchase_id)
    account_id = purchase.account_id or attempt.account_id
    if account_id is None:
        return None
    order_id = await payable_original_order(
        session, recovery_case=case, attempt=attempt, purchase=purchase, rules=original_order
    )
    fixed = RecoveryOption(Route.ORIGINAL_ORDER if order_id else Route.PAYMENT_LINK)
    answer = evaluate_recovery_proposal(
        snapshot,
        RecoveryActionProposal(
            action_type=(
                RecoveryActionType.RESUME_ORIGINAL_ORDER
                if order_id
                else RecoveryActionType.CREATE_PAYMENT_LINK
            ),
            reason="Ask what is allowed now",
            amount_minor=snapshot.amount_minor,
            currency=snapshot.currency,
        ),
        evaluated_at=now,
    )
    # The product knows more reasons to hold back than the policy, for example a missing permission
    # to contact the customer.
    draft = await make_decision(session, recovery_case_id=case.id, as_of=now)
    product_would = draft.decision.selected.intervention is Intervention.SUGGEST_LINK
    allowed = (
        product_would
        and answer.outcome is RecoveryPolicyOutcome.ALLOW
        and (
            order_id is not None
            or original_order is None
            # In the setup with links switched off a person takes over instead.
            or original_order.link_allowed_for(account_id)
        )
    )
    plain = fixed
    if allowed and order_id is not None and original_order is not None:
        said = await hint_now(
            session, purchase_id=purchase.id, as_of=now, enabled=original_order.hints
        )
        fixed = replace(plain, hint=said.hint if said is not None else Hint.NONE)
    return PermittedOptions(
        purchase_id=purchase.id,
        account_id=account_id,
        amount_minor=snapshot.amount_minor,
        currency=snapshot.currency,
        fixed=fixed,
        allowed=tuple(dict.fromkeys((fixed, plain, NO_CONTACT))) if allowed else (),
        policy_answer=answer.outcome.value,
        product_would=draft.decision.selected.intervention.value,
        guardrails=tuple(item.value for item in answer.guardrails),
        claims=tuple(
            (item.evidence_id, item.kind.value)
            for item in (draft.facts.statements if draft.facts is not None else ())
        ),
    )


async def policy_still_allows(
    session: AsyncSession,
    option: RecoveryOption,
    *,
    decision_id: UUID,
    now: datetime,
    original_order: OriginalOrderRules | None,
) -> bool:
    """The question again after a choice. A refusal draws nothing new."""
    found = await permitted_options(
        session, decision_id=decision_id, now=now, original_order=original_order
    )
    return option == NO_CONTACT or (found is not None and option in found.allowed)


async def case_still_allows(
    session: AsyncSession,
    option: RecoveryOption,
    *,
    recovery_case_id: UUID,
    purchase_id: UUID,
    now: datetime,
    original_order: OriginalOrderRules | None,
) -> bool:
    """The same before there is a decision."""
    found = await options_of_case(
        session,
        recovery_case_id=recovery_case_id,
        purchase_id=purchase_id,
        now=now,
        original_order=original_order,
    )
    return option == NO_CONTACT or (found is not None and option in found.allowed)
