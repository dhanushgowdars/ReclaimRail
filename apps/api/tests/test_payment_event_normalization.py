from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.domain.payments import PaymentLifecycleEvent, PaymentState, RefundKind
from app.integrations.razorpay.payment_events import (
    PaymentEventNormalizationError,
    UnsupportedPaymentEventError,
    normalize_razorpay_payment_event,
    timestamp_to_datetime,
)
from app.integrations.razorpay.webhooks import (
    RazorpayWebhookEnvelope,
)

WEBHOOK_EVENT_ID = UUID(
    "12345678-1234-5678-1234-567812345678",
)
PROVIDER_EVENT_ID = "evt_payment_normalization_001"
EVENT_CREATED_AT = 1_787_550_000
PAYMENT_CREATED_AT = 1_787_549_000


def make_envelope(
    *,
    event_type: str = "payment.failed",
    payment_status: str = "failed",
    overrides: dict[str, object] | None = None,
) -> RazorpayWebhookEnvelope:
    payment: dict[str, object] = {
        "id": "pay_reclaimrail_001",
        "entity": "payment",
        "amount": 49_900,
        "currency": "inr",
        "status": payment_status,
        "order_id": "order_reclaimrail_001",
        "method": "upi",
        "created_at": PAYMENT_CREATED_AT,
        "error_code": "BAD_REQUEST_ERROR",
        "error_description": "Payment failed",
        "error_source": "customer",
        "error_step": "payment_authentication",
        "error_reason": "payment_failed",
    }

    if overrides is not None:
        payment.update(overrides)

    return RazorpayWebhookEnvelope(
        entity="event",
        account_id="acc_reclaimrail_test",
        event=event_type,
        contains=["payment"],
        payload={
            "payment": {
                "entity": payment,
            },
        },
        created_at=EVENT_CREATED_AT,
    )


def test_normalizes_failed_payment_without_customer_pii() -> None:
    normalized = normalize_razorpay_payment_event(
        webhook_event_id=WEBHOOK_EVENT_ID,
        provider_event_id=PROVIDER_EVENT_ID,
        envelope=make_envelope(),
    )

    assert normalized.webhook_event_id == WEBHOOK_EVENT_ID
    assert normalized.provider_event_id == PROVIDER_EVENT_ID
    assert normalized.provider == "razorpay"
    assert normalized.account_id == "acc_reclaimrail_test"
    assert normalized.event_type == "payment.failed"

    assert normalized.payment_id == "pay_reclaimrail_001"
    assert normalized.order_id == "order_reclaimrail_001"
    assert normalized.state is PaymentState.FAILED

    assert normalized.amount_minor == 49_900
    assert normalized.currency == "INR"
    assert normalized.method == "upi"

    assert normalized.event_created_at == timestamp_to_datetime(
        EVENT_CREATED_AT,
    )
    assert normalized.payment_created_at == timestamp_to_datetime(
        PAYMENT_CREATED_AT,
    )

    assert normalized.error_code == "BAD_REQUEST_ERROR"
    assert normalized.error_description == "Payment failed"
    assert normalized.error_source == "customer"
    assert normalized.error_step == "payment_authentication"
    assert normalized.error_reason == "payment_failed"

    assert not hasattr(normalized, "email")
    assert not hasattr(normalized, "contact")


@pytest.mark.parametrize(
    ("event_type", "payment_status", "expected_state"),
    [
        (
            "payment.authorized",
            "authorized",
            PaymentState.AUTHORIZED,
        ),
        (
            "payment.captured",
            "captured",
            PaymentState.CAPTURED,
        ),
        (
            "payment.refunded",
            "refunded",
            PaymentState.REFUNDED,
        ),
    ],
)
def test_normalizes_supported_success_events(
    event_type: str,
    payment_status: str,
    expected_state: PaymentState,
) -> None:
    normalized = normalize_razorpay_payment_event(
        webhook_event_id=WEBHOOK_EVENT_ID,
        provider_event_id=PROVIDER_EVENT_ID,
        envelope=make_envelope(
            event_type=event_type,
            payment_status=payment_status,
        ),
    )

    assert normalized.state is expected_state
    assert normalized.event_type == event_type


def test_rejects_unsupported_event_type() -> None:
    with pytest.raises(
        UnsupportedPaymentEventError,
        match="Unsupported Razorpay payment event",
    ):
        normalize_razorpay_payment_event(
            webhook_event_id=WEBHOOK_EVENT_ID,
            provider_event_id=PROVIDER_EVENT_ID,
            envelope=make_envelope(
                event_type="order.paid",
                payment_status="captured",
            ),
        )


def test_rejects_missing_payment_object() -> None:
    envelope = RazorpayWebhookEnvelope(
        entity="event",
        account_id="acc_reclaimrail_test",
        event="payment.failed",
        contains=["payment"],
        payload={},
        created_at=EVENT_CREATED_AT,
    )

    with pytest.raises(
        PaymentEventNormalizationError,
        match="does not contain a payment object",
    ):
        normalize_razorpay_payment_event(
            webhook_event_id=WEBHOOK_EVENT_ID,
            provider_event_id=PROVIDER_EVENT_ID,
            envelope=envelope,
        )


def test_rejects_event_and_status_mismatch() -> None:
    with pytest.raises(
        PaymentEventNormalizationError,
        match="do not match",
    ):
        normalize_razorpay_payment_event(
            webhook_event_id=WEBHOOK_EVENT_ID,
            provider_event_id=PROVIDER_EVENT_ID,
            envelope=make_envelope(
                event_type="payment.failed",
                payment_status="authorized",
            ),
        )


def test_rejects_invalid_payment_entity() -> None:
    with pytest.raises(
        PaymentEventNormalizationError,
        match="invalid payment entity",
    ):
        normalize_razorpay_payment_event(
            webhook_event_id=WEBHOOK_EVENT_ID,
            provider_event_id=PROVIDER_EVENT_ID,
            envelope=make_envelope(
                overrides={
                    "amount": -1,
                },
            ),
        )


def test_uses_event_timestamp_when_payment_timestamp_is_missing() -> None:
    normalized = normalize_razorpay_payment_event(
        webhook_event_id=WEBHOOK_EVENT_ID,
        provider_event_id=PROVIDER_EVENT_ID,
        envelope=make_envelope(
            overrides={
                "created_at": None,
            },
        ),
    )

    assert normalized.payment_created_at == normalized.event_created_at


@pytest.mark.parametrize(
    ("status", "refunded", "state"),
    [("captured", 20_000, PaymentState.CAPTURED), ("refunded", 49_900, PaymentState.REFUNDED)],
)
def test_partial_and_full_refunds_keep_the_refunded_amount(
    status: str, refunded: int, state: PaymentState
) -> None:
    normalized = normalize_razorpay_payment_event(
        webhook_event_id=WEBHOOK_EVENT_ID,
        provider_event_id=PROVIDER_EVENT_ID,
        envelope=make_envelope(
            event_type="refund.processed",
            payment_status=status,
            overrides={"amount_refunded": refunded},
        ),
    )

    assert normalized.state is state
    assert normalized.amount_refunded_minor == refunded


@pytest.mark.parametrize("notes", [[], None, {}, {"purchase_id": ""}, {"purchase_id": {"a": 1}}])
def test_missing_or_odd_notes_give_no_purchase_number(notes: object) -> None:
    normalized = normalize_razorpay_payment_event(
        webhook_event_id=WEBHOOK_EVENT_ID,
        provider_event_id=PROVIDER_EVENT_ID,
        envelope=make_envelope(overrides={"notes": notes}),
    )

    assert normalized.merchant_reference is None
    assert normalized.recovery_action_id is None


def test_only_the_purchase_number_and_our_marker_are_read_from_notes() -> None:
    action_id = "0b9f1c52-5a51-4d8e-9d0c-9a4f2d1f7b11"
    normalized = normalize_razorpay_payment_event(
        webhook_event_id=WEBHOOK_EVENT_ID,
        provider_event_id=PROVIDER_EVENT_ID,
        envelope=make_envelope(
            overrides={
                "notes": {
                    "purchase_id": " P-1 ",
                    "recovery_action_id": action_id,
                    "email": "person@example.com",
                },
            },
        ),
    )

    assert normalized.merchant_reference == "P-1"
    assert normalized.recovery_action_id == UUID(action_id)
    assert "person@example.com" not in repr(normalized)


def refund_envelope(
    event_type: str, *, payment_status: str = "captured", **changes: object
) -> RazorpayWebhookEnvelope:
    envelope = make_envelope(event_type=event_type, payment_status=payment_status)
    refund = {
        "id": "rfnd_1",
        "entity": "refund",
        "amount": 20_000,
        "currency": "inr",
        "payment_id": envelope.payload["payment"]["entity"]["id"],
        "created_at": 1_700_000_000,
        "notes": {"private": "never read"},
    } | changes
    envelope.payload["refund"] = {"entity": refund}
    return envelope


def read_refund(envelope: RazorpayWebhookEnvelope) -> PaymentLifecycleEvent:
    return normalize_razorpay_payment_event(
        webhook_event_id=WEBHOOK_EVENT_ID, provider_event_id=PROVIDER_EVENT_ID, envelope=envelope
    )


@pytest.mark.parametrize("kind", list(RefundKind))
@pytest.mark.parametrize("payment_status", ["captured", "refunded"])
def test_the_three_words_about_a_refund_are_read(kind: RefundKind, payment_status: str) -> None:
    found = read_refund(refund_envelope(f"refund.{kind.value}", payment_status=payment_status))
    assert found.state.value == payment_status
    assert found.refund is not None
    assert (found.refund.kind, found.refund.refund_id) == (kind, "rfnd_1")
    assert (found.refund.amount_minor, found.refund.currency) == (20_000, "INR")
    assert found.refund.happened_at == found.event_created_at
    assert found.refund.refund_created_at == datetime.fromtimestamp(1_700_000_000, tz=UTC)
    assert found.refund.contradicts_itself is False


@pytest.mark.parametrize(
    ("event", "status", "contradicts"),
    [
        ("created", "pending", False),
        ("created", "processed", False),
        ("processed", "processed", False),
        ("processed", "failed", True),
        ("processed", "pending", True),
        ("failed", "failed", False),
        ("failed", "processed", True),
    ],
)
def test_a_refund_whose_state_denies_its_event_is_marked(
    event: str, status: str, contradicts: bool
) -> None:
    found = read_refund(refund_envelope(f"refund.{event}", status=status))
    assert found.refund is not None and found.refund.contradicts_itself is contradicts


@pytest.mark.parametrize(
    "changes",
    [
        {"payment_id": "pay_other"},
        {"amount": 0},
        {"amount": 2**63},
        {"currency": "RUPEE"},
        {"id": ""},
        {"entity": "payment"},
    ],
)
def test_a_refund_that_cannot_be_read_is_an_error_and_not_a_guess(
    changes: dict[str, object],
) -> None:
    with pytest.raises(PaymentEventNormalizationError):
        read_refund(refund_envelope("refund.processed", **changes))


def test_only_a_processed_refund_may_come_without_the_refund_itself() -> None:
    without = make_envelope(event_type="refund.processed", payment_status="captured")
    assert read_refund(without).refund is None
    for event_type in ("refund.created", "refund.failed"):
        with pytest.raises(PaymentEventNormalizationError):
            read_refund(make_envelope(event_type=event_type, payment_status="captured"))


def test_a_total_that_is_not_told_is_not_zero() -> None:
    envelope = make_envelope(overrides={"amount_refunded": None})
    assert read_refund(envelope).amount_refunded_minor is None
