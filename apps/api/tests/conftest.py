from collections.abc import Awaitable, Callable
from datetime import datetime
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchasePaidSource, PurchaseStatus
from app.services import (
    payment_projector,
    purchase_service,
    recovery_action_executor,
    recovery_case_service,
    recovery_compensation_service,
    recovery_message_executor,
    recovery_outcome_reconciler,
    recovery_plan_service,
)

PURCHASE_LOCKING_MODULES = (
    payment_projector,
    recovery_action_executor,
    recovery_case_service,
    recovery_compensation_service,
    recovery_message_executor,
    recovery_outcome_reconciler,
    recovery_plan_service,
)


@pytest.fixture(autouse=True)
def configured_reviewer_access(monkeypatch: pytest.MonkeyPatch):
    """Give endpoint tests an explicit non-production reviewer credential."""

    monkeypatch.setenv("RECLAIMRAIL_REVIEWER_ACCESS_TOKEN", "reviewer-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def purchase_for_scripted_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer purchase lookups for unit tests whose session is a scripted mock.

    Tests with a real database session always use the real purchase service.
    """
    real_lock_purchase = purchase_service.lock_purchase_for_attempt
    real_lock_actions: Callable[..., Awaitable[None]] = (
        recovery_compensation_service._lock_actions_before_case
    )

    async def lock_purchase(
        session: AsyncSession,
        payment_attempt: PaymentAttempt,
        *,
        observed_at: datetime,
    ) -> Purchase:
        if not isinstance(session, Mock):
            return await real_lock_purchase(session, payment_attempt, observed_at=observed_at)
        purchase = Purchase(id=uuid4(), status=PurchaseStatus.UNPAID.value, version=0)
        if purchase_service.payment_attempt_succeeded(payment_attempt):
            purchase_service.record_purchase_success(
                purchase,
                source=PurchasePaidSource.CUSTOMER_PAYMENT,
                provider_payment_ids=(payment_attempt.provider_payment_id,),
                paid_at=observed_at,
            )
        return purchase

    async def lock_actions(session: AsyncSession, recovery_case_id: UUID) -> None:
        if not isinstance(session, Mock):
            await real_lock_actions(session, recovery_case_id)

    for module in PURCHASE_LOCKING_MODULES:
        monkeypatch.setattr(module, "lock_purchase_for_attempt", lock_purchase)
    monkeypatch.setattr(recovery_compensation_service, "_lock_actions_before_case", lock_actions)
