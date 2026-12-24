from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Final, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

from app.domain.payments import (
    PaymentLifecycleEvent,
    PaymentState,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkStatus,
)
from app.integrations.razorpay.references import (
    keep_reference_notes,
    merchant_reference,
    recovery_action_id,
)
from app.integrations.razorpay.webhooks import (
    RazorpayWebhookEnvelope,
)

EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
MAX_PROVIDER_TIMESTAMP: Final = 253_402_300_799

PAYMENT_EVENT_STATES: Final[Mapping[str, frozenset[PaymentState]]] = {
    "payment.authorized": frozenset({PaymentState.AUTHORIZED}),
    "payment.captured": frozenset({PaymentState.CAPTURED}),
    "payment.failed": frozenset({PaymentState.FAILED}),
    "payment.refunded": frozenset({PaymentState.REFUNDED}),
    # A partly refunded payment stays captured.
    "refund.processed": frozenset({PaymentState.CAPTURED, PaymentState.REFUNDED}),
}

PAYMENT_LINK_EVENT_STATUSES: Final[Mapping[str, RazorpayPaymentLinkStatus]] = {
    "payment_link.created": RazorpayPaymentLinkStatus.CREATED,
    "payment_link.partially_paid": RazorpayPaymentLinkStatus.PARTIALLY_PAID,
    "payment_link.paid": RazorpayPaymentLinkStatus.PAID,
    "payment_link.expired": RazorpayPaymentLinkStatus.EXPIRED,
    "payment_link.cancelled": RazorpayPaymentLinkStatus.CANCELLED,
}


class PaymentEventNormalizationError(ValueError):
    pass


class UnsupportedPaymentEventError(
    PaymentEventNormalizationError,
):
    pass


class RazorpayPaymentEntity(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    entity: Literal["payment"]
    amount: int = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)
    status: str = Field(min_length=1, max_length=32)

    order_id: str | None = Field(
        default=None,
        max_length=128,
    )
    method: str | None = Field(
        default=None,
        max_length=64,
    )
    created_at: int | None = Field(
        default=None,
        ge=0,
        le=MAX_PROVIDER_TIMESTAMP,
    )

    amount_refunded: int | None = Field(default=None, ge=0)
    notes: dict[str, str] = Field(default_factory=dict)

    error_code: str | None = Field(
        default=None,
        max_length=128,
    )
    error_description: str | None = Field(
        default=None,
        max_length=1000,
    )
    error_source: str | None = Field(
        default=None,
        max_length=128,
    )
    error_step: str | None = Field(
        default=None,
        max_length=128,
    )
    error_reason: str | None = Field(
        default=None,
        max_length=128,
    )

    model_config = ConfigDict(
        extra="ignore",
        str_strip_whitespace=True,
    )

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.upper()

    @field_validator("notes", mode="before")
    @classmethod
    def drop_other_notes(cls, value: object) -> dict[str, str]:
        return keep_reference_notes(value)


class RazorpayPaymentLinkWebhookEvent(BaseModel):
    """Sanitised Payment Link state received through a signed webhook."""

    provider_event_id: str = Field(min_length=1, max_length=128)
    event_type: str = Field(min_length=1, max_length=128)
    payment_link: RazorpayPaymentLink

    model_config = ConfigDict(extra="forbid")


def timestamp_to_datetime(timestamp: int) -> datetime:
    return EPOCH + timedelta(seconds=timestamp)


def normalize_razorpay_payment_event(
    *,
    webhook_event_id: UUID,
    provider_event_id: str,
    envelope: RazorpayWebhookEnvelope,
) -> PaymentLifecycleEvent:
    expected_states = PAYMENT_EVENT_STATES.get(
        envelope.event,
    )

    if expected_states is None:
        raise UnsupportedPaymentEventError(
            f"Unsupported Razorpay payment event: {envelope.event}",
        )

    payment_wrapper = envelope.payload.get("payment")

    if not isinstance(payment_wrapper, dict):
        raise PaymentEventNormalizationError(
            "Webhook payload does not contain a payment object",
        )

    payment_payload = payment_wrapper.get("entity")

    if not isinstance(payment_payload, dict):
        raise PaymentEventNormalizationError(
            "Webhook payment object does not contain an entity",
        )

    try:
        payment = RazorpayPaymentEntity.model_validate(
            payment_payload,
        )
    except ValidationError as error:
        raise PaymentEventNormalizationError(
            "Webhook contains an invalid payment entity",
        ) from error

    try:
        provider_state = PaymentState(payment.status)
    except ValueError as error:
        raise PaymentEventNormalizationError(
            f"Unsupported Razorpay payment status: {payment.status}",
        ) from error

    if provider_state not in expected_states:
        raise PaymentEventNormalizationError(
            (
                "Webhook event and payment status do not match: "
                f"{envelope.event} != {payment.status}"
            ),
        )

    event_created_at = timestamp_to_datetime(
        envelope.created_at,
    )
    payment_created_at = timestamp_to_datetime(
        payment.created_at if payment.created_at is not None else envelope.created_at
    )

    return PaymentLifecycleEvent(
        webhook_event_id=webhook_event_id,
        provider_event_id=provider_event_id,
        provider="razorpay",
        account_id=envelope.account_id,
        event_type=envelope.event,
        payment_id=payment.id,
        order_id=payment.order_id,
        state=provider_state,
        amount_minor=payment.amount,
        currency=payment.currency,
        method=payment.method,
        event_created_at=event_created_at,
        payment_created_at=payment_created_at,
        error_code=payment.error_code,
        error_description=payment.error_description,
        error_source=payment.error_source,
        error_step=payment.error_step,
        error_reason=payment.error_reason,
        merchant_reference=merchant_reference(payment.notes),
        recovery_action_id=recovery_action_id(payment.notes),
        amount_refunded_minor=(
            payment.amount
            if provider_state is PaymentState.REFUNDED
            else min(payment.amount_refunded or 0, payment.amount)
        ),
    )


def normalize_razorpay_payment_link_event(
    *,
    provider_event_id: str,
    envelope: RazorpayWebhookEnvelope,
) -> RazorpayPaymentLinkWebhookEvent:
    """Validate one signed Razorpay Payment Link lifecycle event."""

    expected_status = PAYMENT_LINK_EVENT_STATUSES.get(envelope.event)
    if expected_status is None:
        raise UnsupportedPaymentEventError(
            f"Unsupported Razorpay Payment Link event: {envelope.event}",
        )

    payment_link_wrapper = envelope.payload.get("payment_link")
    if not isinstance(payment_link_wrapper, dict):
        raise PaymentEventNormalizationError(
            "Webhook payload does not contain a payment_link object",
        )

    payment_link_payload = payment_link_wrapper.get("entity")
    if not isinstance(payment_link_payload, dict):
        raise PaymentEventNormalizationError(
            "Webhook payment_link object does not contain an entity",
        )

    try:
        payment_link = RazorpayPaymentLink.model_validate(payment_link_payload)
    except ValidationError as error:
        raise PaymentEventNormalizationError(
            "Webhook contains an invalid Payment Link entity",
        ) from error

    if payment_link.status is not expected_status:
        raise PaymentEventNormalizationError(
            (
                "Webhook event and Payment Link status do not match: "
                f"{envelope.event} != {payment_link.status.value}"
            ),
        )

    # The signed payment_link.paid event carries the payment beside the link.
    payment_wrapper = envelope.payload.get("payment")
    payment_payload = payment_wrapper.get("entity") if isinstance(payment_wrapper, dict) else None
    payment_id = payment_payload.get("id") if isinstance(payment_payload, dict) else None
    if (
        payment_link.status is RazorpayPaymentLinkStatus.PAID
        and isinstance(payment_id, str)
        and 0 < len(payment_id) <= 128
        and payment_id not in payment_link.payment_ids
    ):
        payment_link = payment_link.model_copy(
            update={"payment_ids": (*payment_link.payment_ids, payment_id)},
        )

    return RazorpayPaymentLinkWebhookEvent(
        provider_event_id=provider_event_id,
        event_type=envelope.event,
        payment_link=payment_link,
    )
