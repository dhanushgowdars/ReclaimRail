from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.webhook import (
    WebhookEvent,
    WebhookProcessingStatus,
)
from app.domain.payments import MAX_EVENT_AGE, PROVIDER_API_EVIDENCE_LABEL, PaymentState
from app.domain.recovery.contracts import PaymentEvidenceSource
from app.integrations.razorpay.payment_events import (
    PaymentEventNormalizationError,
    UnsupportedPaymentEventError,
    normalize_razorpay_payment_event,
    normalize_razorpay_payment_link_event,
)
from app.integrations.razorpay.webhooks import (
    RazorpayWebhookEnvelope,
)
from app.services.payment_lab_webhook_correlation import (
    PaymentLabWebhookCorrelationError,
    apply_payment_lab_webhook_correlation,
    prepare_payment_lab_webhook_correlation,
)
from app.services.payment_projector import (
    PaymentProjectionConflictError,
    PaymentProjectionResult,
    project_payment_lifecycle_event,
)
from app.services.recovery_outcome_reconciler import (
    RecoveryOutcomeProviderEvidenceError,
    RecoveryOutcomeReconciliationNotReadyError,
    reconcile_recovery_payment_link_webhook,
)
from app.services.shadow_parts import DOWNTIME_EVENTS, note_downtime_event, note_failed_payment


class PaymentWebhookDisposition(StrEnum):
    PROJECTED = "projected"
    DUPLICATE = "duplicate"
    SKIPPED = "skipped"
    FAILED = "failed"


class PaymentWebhookEventNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class PaymentWebhookProcessingResult:
    webhook_event_id: UUID
    disposition: PaymentWebhookDisposition
    projection: PaymentProjectionResult | None
    error: str | None


async def lock_canonical_webhook_event(
    session: AsyncSession,
    webhook_event_id: UUID,
) -> WebhookEvent | None:
    statement = (
        select(WebhookEvent)
        .where(
            WebhookEvent.id == webhook_event_id,
        )
        .with_for_update()
    )

    result = await session.execute(statement)
    return result.scalar_one_or_none()


async def complete_without_projection(
    session: AsyncSession,
    webhook_event: WebhookEvent,
    *,
    disposition: PaymentWebhookDisposition,
    processed_at: datetime,
    error: str | None,
) -> PaymentWebhookProcessingResult:
    webhook_event.processing_status = (
        WebhookProcessingStatus.FAILED.value
        if disposition is PaymentWebhookDisposition.FAILED
        else WebhookProcessingStatus.PROCESSED.value
    )
    webhook_event.processed_at = processed_at

    await session.flush()

    return PaymentWebhookProcessingResult(
        webhook_event_id=webhook_event.id,
        disposition=disposition,
        projection=None,
        error=error,
    )


async def process_canonical_payment_webhook(
    session: AsyncSession,
    webhook_event_id: UUID,
    *,
    processed_at: datetime,
    asked_at_version: int | None = None,
) -> PaymentWebhookProcessingResult:
    """
    Normalize and project a canonical webhook inside the caller's transaction.

    Permanent payload failures are recorded as failed. Transient database
    failures are allowed to propagate so the worker can roll back and retry.
    ``asked_at_version``: see project_payment_lifecycle_event.
    """
    webhook_event = await lock_canonical_webhook_event(
        session,
        webhook_event_id,
    )

    if webhook_event is None:
        raise PaymentWebhookEventNotFoundError(
            f"Canonical webhook event was not found: {webhook_event_id}",
        )

    webhook_event.processing_status = WebhookProcessingStatus.PROCESSING.value

    if (
        webhook_event.provider_created_at is not None
        and webhook_event.provider_created_at < processed_at - MAX_EVENT_AGE
        and not webhook_event.provider_event_id.startswith("provider-api:")
    ):
        return await complete_without_projection(
            session,
            webhook_event,
            disposition=PaymentWebhookDisposition.SKIPPED,
            processed_at=processed_at,
            error="Signed event stored but not projected because it exceeded the event-age policy",
        )

    if webhook_event.provider != "razorpay":
        return await complete_without_projection(
            session,
            webhook_event,
            disposition=PaymentWebhookDisposition.FAILED,
            processed_at=processed_at,
            error=(f"Unsupported webhook provider: {webhook_event.provider}"),
        )

    try:
        envelope = RazorpayWebhookEnvelope.model_validate(
            webhook_event.payload,
        )
    except ValidationError:
        return await complete_without_projection(
            session,
            webhook_event,
            disposition=PaymentWebhookDisposition.FAILED,
            processed_at=processed_at,
            error="Canonical webhook contains an invalid envelope",
        )

    if webhook_event.event_type.startswith(DOWNTIME_EVENTS):
        # It says nothing about a payment and never reaches the payment code. The event is stored
        # already. A part in the shadow may read it later, and nothing decides with it yet.
        noted = await note_downtime_event(session, webhook_event.id, at=processed_at)
        return await complete_without_projection(
            session,
            webhook_event,
            disposition=(
                PaymentWebhookDisposition.PROJECTED if noted else PaymentWebhookDisposition.SKIPPED
            ),
            processed_at=processed_at,
            error=None,
        )

    try:
        payment_link_event = normalize_razorpay_payment_link_event(
            provider_event_id=webhook_event.provider_event_id,
            envelope=envelope,
        )
    except UnsupportedPaymentEventError:
        payment_link_event = None
    except PaymentEventNormalizationError as error:
        if webhook_event.event_type.startswith("payment_link."):
            return await complete_without_projection(
                session,
                webhook_event,
                disposition=PaymentWebhookDisposition.FAILED,
                processed_at=processed_at,
                error=str(error),
            )
        payment_link_event = None

    if payment_link_event is not None:
        try:
            outcome = await reconcile_recovery_payment_link_webhook(
                session,
                payment_link=payment_link_event.payment_link,
                provider_event_id=payment_link_event.provider_event_id,
                reconciled_at=processed_at,
            )
        except RecoveryOutcomeReconciliationNotReadyError:
            # Payment Link webhooks may arrive before the recovery-action
            # transaction is visible to this consumer.  Do not dead-letter a
            # valid signed provider event in that race: the outcome worker is
            # the durable polling fallback and will reconcile the same link
            # once the action becomes eligible.
            return await complete_without_projection(
                session,
                webhook_event,
                disposition=PaymentWebhookDisposition.SKIPPED,
                processed_at=processed_at,
                error=None,
            )
        except RecoveryOutcomeProviderEvidenceError as error:
            return await complete_without_projection(
                session,
                webhook_event,
                disposition=PaymentWebhookDisposition.FAILED,
                processed_at=processed_at,
                error=str(error),
            )

        return await complete_without_projection(
            session,
            webhook_event,
            disposition=(
                PaymentWebhookDisposition.PROJECTED
                if outcome is not None
                else PaymentWebhookDisposition.SKIPPED
            ),
            processed_at=processed_at,
            error=None,
        )

    try:
        lifecycle_event = normalize_razorpay_payment_event(
            webhook_event_id=webhook_event.id,
            provider_event_id=webhook_event.provider_event_id,
            envelope=envelope,
        )
    except UnsupportedPaymentEventError:
        return await complete_without_projection(
            session,
            webhook_event,
            disposition=PaymentWebhookDisposition.SKIPPED,
            processed_at=processed_at,
            error=None,
        )
    except PaymentEventNormalizationError as error:
        return await complete_without_projection(
            session,
            webhook_event,
            disposition=PaymentWebhookDisposition.FAILED,
            processed_at=processed_at,
            error=str(error),
        )

    try:
        payment_lab_correlation = await prepare_payment_lab_webhook_correlation(
            session,
            lifecycle_event,
        )
    except PaymentLabWebhookCorrelationError as error:
        return await complete_without_projection(
            session,
            webhook_event,
            disposition=PaymentWebhookDisposition.FAILED,
            processed_at=processed_at,
            error=str(error),
        )

    try:
        evidence_source = (
            PaymentEvidenceSource.PROVIDER_PAYMENT_API
            if webhook_event.payload.get("reclaimrail_evidence_source")
            == PROVIDER_API_EVIDENCE_LABEL
            and webhook_event.provider_event_id.startswith("provider-api:")
            else PaymentEvidenceSource.VERIFIED_WEBHOOK
        )
        # Nothing of a refused event stays. The savepoint keeps the lock on the event itself.
        async with session.begin_nested():
            projection = await project_payment_lifecycle_event(
                session,
                lifecycle_event,
                processed_at=processed_at,
                evidence_content_sha256=webhook_event.payload_sha256,
                evidence_source=evidence_source,
                asked_at_version=asked_at_version,
            )
    except PaymentProjectionConflictError as error:
        return await complete_without_projection(
            session,
            webhook_event,
            disposition=PaymentWebhookDisposition.FAILED,
            processed_at=processed_at,
            error=str(error),
        )

    if payment_lab_correlation is not None:
        apply_payment_lab_webhook_correlation(
            payment_lab_correlation,
            lifecycle_event,
            projection,
            observed_at=processed_at,
            evidence_source=(
                str(webhook_event.payload.get("reclaimrail_evidence_source"))
                if webhook_event.payload.get("reclaimrail_evidence_source")
                else "signed_webhook"
            ),
        )

    webhook_event.processing_status = WebhookProcessingStatus.PROCESSED.value

    if webhook_event.processed_at is None:
        webhook_event.processed_at = processed_at

    await session.flush()
    if not projection.duplicate and lifecycle_event.state is PaymentState.FAILED:
        await note_failed_payment(session, projection.payment_attempt_id, at=processed_at)

    return PaymentWebhookProcessingResult(
        webhook_event_id=webhook_event.id,
        disposition=(
            PaymentWebhookDisposition.DUPLICATE
            if projection.duplicate
            else PaymentWebhookDisposition.PROJECTED
        ),
        projection=projection,
        error=None,
    )
