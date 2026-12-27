"""Razorpay's published reasons for a failed payment, as a table. No AI, no network.

Read on 25 December 2026 from the pages named below. Only what the pages say is written here:
one named cause, several, or none. Where two pages disagree, both stay and the cause is uncertain.
Razorpay can add reasons at any time, so an unknown one is normal and means "cannot be known".

Nothing here says whether money moved or whether a payment can still succeed. See
``app.domain.payments.diagnosis``.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from app.domain.payments.diagnosis import (
    AttemptDiagnosis,
    CauseStatus,
    DocumentedStep,
    FailedAttempt,
    FailureCause,
    Gap,
    stated,
)

READ_ON: Final = "2026-12-25"
_DOCS: Final = "https://razorpay.com/docs/errors/payments/"
LIST_PAGE: Final = _DOCS + "list.md"
CARDS_PAGE: Final = _DOCS + "cards.md"
PARAMETERS_PAGE: Final = _DOCS + "payment-methods-error-parameters.md"

_C = FailureCause
_S = DocumentedStep


@dataclass(frozen=True, slots=True)
class DocumentedReason:
    causes: tuple[FailureCause, ...]
    advice: tuple[DocumentedStep, ...]
    documents: tuple[str, ...] = (LIST_PAGE,)
    pages_disagree: bool = False


# (causes named by the page, its advice, the reasons). No cause: the page names none.
_LISTED: Final = (
    (
        (_C.WRONG_DETAILS,),
        (_S.CORRECT_DETAILS,),
        (
            "bank_account_validation_failed",
            "card_number_invalid",
            "incorrect_atm_pin",
            "incorrect_card_details",
            "incorrect_card_expiry_date",
            "incorrect_cardholder_name",
            "incorrect_cvv",
            "incorrect_otp",
            "incorrect_pin",
            "invalid_mobile_number",
            "invalid_user_details",
            "invalid_vpa",
            "mobile_number_invalid",
        ),
    ),
    (
        (_C.WRONG_DETAILS,),
        (_S.TRY_LATER,),
        (
            "otp_attempts_exceeded",
            "pin_attempts_exceeded",
        ),
    ),
    ((_C.INSUFFICIENT_FUNDS,), (_S.OTHER_METHOD,), ("insufficient_funds",)),
    (
        (_C.LIMIT_REACHED,),
        (_S.OTHER_METHOD,),
        (
            "credit_limit_exceeded",
            "transaction_frequency_limit_exceeded",
            "transaction_limit_exceeded",
        ),
    ),
    (
        (_C.LIMIT_REACHED,),
        (
            _S.OTHER_METHOD,
            _S.TRY_LATER,
        ),
        (
            "transaction_daily_count_exceeded",
            "transaction_daily_limit_exceeded",
        ),
    ),
    (
        (_C.INSTRUMENT_UNUSABLE,),
        (_S.OTHER_METHOD,),
        (
            "bank_account_invalid",
            "card_expired",
            "card_type_invalid",
            "credit_not_permitted",
            "debit_instrument_blocked",
            "funds_blocked_by_mandate",
            "international_transaction_not_allowed",
            "invalid_device",
            "psp_app_not_supported",
            "psp_not_registered",
            "transaction_on_vpa_restricted",
            "upi_autopay_not_supported_on_psp",
            "user_not_eligible",
        ),
    ),
    (
        (_C.INSTRUMENT_UNUSABLE,),
        (
            _S.CORRECT_DETAILS,
            _S.OTHER_METHOD,
        ),
        (
            "card_not_enrolled",
            "credit_limit_expired",
            "credit_limit_inactive",
            "credit_limit_not_approved",
            "debit_instrument_inactive",
            "pin_not_set",
            "user_not_registered_for_netbanking",
        ),
    ),
    ((_C.DECLINED_BY_BANK,), (_S.OTHER_METHOD,), ("card_declined",)),
    ((_C.RISK_CHECK,), (_S.OTHER_METHOD,), ("payment_risk_check_failed",)),
    (
        (_C.BANK_OR_APP_DOWN,),
        (_S.OTHER_METHOD,),
        (
            "bank_technical_error",
            "psp_app_not_available",
            "psp_not_available",
            "upi_app_technical_error",
            "vpa_resolution_failed",
        ),
    ),
    (
        (_C.BANK_OR_APP_DOWN,),
        (_S.TRY_AGAIN,),
        (
            "bank_cutoff_in_progress",
            "bank_not_available",
        ),
    ),
    (
        (_C.BANK_OR_APP_DOWN,),
        (
            _S.TRY_LATER,
            _S.OTHER_METHOD,
        ),
        ("issuer_technical_error",),
    ),
    (
        (_C.PROVIDER_PROBLEM,),
        (_S.TRY_LATER,),
        (
            "gateway_technical_error",
            "payment_declined_due_to_high_traffic",
            "server_error",
        ),
    ),
    (
        (_C.PROVIDER_PROBLEM,),
        (_S.TRY_AGAIN,),
        (
            "duplicate_rrn_found",
            "invalid_response_from_gateway",
        ),
    ),
    ((_C.PROVIDER_PROBLEM,), (_S.CONTACT_PROVIDER,), ("capture_failed",)),
    (
        (_C.NOT_FINISHED_IN_TIME,),
        (_S.TRY_AGAIN,),
        (
            "mandate_creation_expired",
            "otp_expired",
            "payment_collect_request_expired",
            "payment_session_expired",
        ),
    ),
    (
        (_C.SHOP_SETUP,),
        (_S.SHOP_CORRECTS,),
        (
            "amount_less_than_minimum_amount",
            "compliance_violation",
            "duplicate_refund_id",
            "duplicate_request",
            "emi_greater_than_max_amount",
            "emi_plan_unavailable",
            "input_validation_failed",
            "invalid_amount",
            "invalid_currency",
            "invalid_email",
            "invalid_order_id",
            "invalid_request",
            "live_mode_not_enabled",
            "mcc_amount_limit_exceeded",
            "mismatch_in_transaction_details",
            "order_amount_mismatch",
            "order_payment_method_mismatch",
            "payment_amount_tampered",
            "record_not_found",
            "recurring_payment_not_enabled",
            "upi_collect_not_enabled",
            "upi_intent_not_enabled",
        ),
    ),
    (
        (_C.SHOP_SETUP,),
        (_S.CONTACT_PROVIDER,),
        (
            "bank_not_enabled",
            "beneficiary_account_does_not_exist",
            "beneficiary_account_dormant",
            "card_network_not_enabled",
            "collect_on_mcc_blocked",
            "merchant_not_activated",
            "payment_method_not_enabled",
            "refund_limit_crossed",
        ),
    ),
    ((_C.ORDER_ALREADY_PAID,), (_S.DO_NOT_COLLECT,), ("order_already_paid",)),
    (
        (
            _C.WRONG_DETAILS,
            _C.CANCELLED_BY_CUSTOMER,
        ),
        (_S.CORRECT_DETAILS,),
        ("authentication_failed",),
    ),
    # Only the page about cards also names a downtime of the bank. See ``_CARDS``.
    ((_C.CANCELLED_BY_CUSTOMER,), (_S.TRY_AGAIN,), ("payment_cancelled",)),
    (
        (
            _C.NOT_FINISHED_IN_TIME,
            _C.NO_BANK_ANSWER,
        ),
        (_S.TRY_AGAIN,),
        ("payment_timed_out",),
    ),
    (
        (
            _C.BANK_OR_APP_DOWN,
            _C.WRONG_DETAILS,
        ),
        (
            _S.CORRECT_DETAILS,
            _S.OTHER_METHOD,
        ),
        ("authorisation_declined_by_psp",),
    ),
    (
        (
            _C.PROVIDER_PROBLEM,
            _C.NO_BANK_ANSWER,
        ),
        (_S.TRY_AGAIN,),
        (
            "request_timed_out",
            "verification_failed",
        ),
    ),
    (
        (),
        (_S.OTHER_METHOD,),
        (
            "debit_declined",
            "payment_declined",
            "payment_failed",
        ),
    ),
    (
        (),
        (_S.TRY_AGAIN,),
        (
            "credit_failed",
            "mandate_creation_declined",
            "mandate_creation_failed",
            "mandate_creation_timeout",
            "reqauth_mandate_not_acknowledged",
        ),
    ),
    (
        (),
        (_S.TRY_LATER,),
        (
            "collect_request_pending",
            "payment_pending",
            "payment_pending_approval",
        ),
    ),
    ((), (_S.CONTACT_PROVIDER,), ("deemed_transaction",)),
)

REASONS: Final[Mapping[str, DocumentedReason]] = MappingProxyType(
    {
        reason: DocumentedReason(causes, advice)
        for causes, advice, reasons in _LISTED
        for reason in reasons
    }
)

# The page about cards says something else, or something more, than the list.
_CARDS: Final[Mapping[str, DocumentedReason]] = MappingProxyType(
    {
        # The list: no error code from the bank or wallet. Cards: declined by the customer's bank.
        "payment_failed": DocumentedReason(
            (_C.DECLINED_BY_BANK, _C.BANK_OR_APP_DOWN),
            (_S.OTHER_METHOD, _S.ASK_BANK),
            (LIST_PAGE, CARDS_PAGE),
            pages_disagree=True,
        ),
        # The list: cancelled by the customer. Cards: that, or a downtime of the bank.
        "payment_cancelled": DocumentedReason(
            (_C.CANCELLED_BY_CUSTOMER, _C.BANK_OR_APP_DOWN),
            (_S.TRY_AGAIN,),
            (LIST_PAGE, CARDS_PAGE),
            pages_disagree=True,
        ),
        # Only on the page about cards.
        "card_disabled_for_online_payments": DocumentedReason(
            (_C.INSTRUMENT_UNUSABLE,), (_S.CORRECT_DETAILS, _S.OTHER_METHOD), (CARDS_PAGE,)
        ),
    }
)

# The list names four sources for every method; the parameter page names more for each one.
_EVERYWHERE: Final = frozenset({"customer", "business", "gateway", "razorpay", "internal"})
SOURCES: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        "card": _EVERYWHERE | {"issuer_bank"},
        "upi": _EVERYWHERE | {"customer_psp", "network", "issuer_bank", "beneficiary_bank"},
        "netbanking": _EVERYWHERE | {"issuer_bank"},
        "wallet": _EVERYWHERE | {"issuer"},
        "cardless_emi": _EVERYWHERE | {"network", "issuer"},
        "emandate": _EVERYWHERE | {"bank", "issuer_bank"},
    }
)
_UPI_STEPS: Final = (
    "payment_request_beneficiary_details",
    "payment_response_beneficiary_details",
    "payment_authentication_request",
    "payment_authentication_response",
    "payment_debit_request",
    "payment_debit_response",
    "payment_credit_request",
    "payment_credit_response",
    "payment_status_request",
    "payment_status_response",
)
STEPS: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        "card": frozenset(
            {
                "payment_initiation",
                "card_enrollment_check",
                "payment_authentication",
                "payment_authorization",
                "payment_capture",
            }
        ),
        "upi": frozenset(
            {
                "mandate_creation",
                "payment_initiation",
                "payment_creation",
                "payment_authentication",
                "payment_request",
                "payment_response",
                "refund_request",
                *_UPI_STEPS,
            }
        ),
        "netbanking": frozenset(
            {"payment_initiation", "payment_authentication", "payment_authorization"}
        ),
        "wallet": frozenset(
            {
                "payment_initiation",
                "payment_eligibility_check",
                "payment_authentication",
                "payment_authorization",
            }
        ),
    }
)
# ``source`` says where the error began. It can decide between causes the page names, and only
# between those: it never adds a cause.
_ON_THE_CUSTOMERS_SIDE: Final = frozenset(
    {_C.WRONG_DETAILS, _C.CANCELLED_BY_CUSTOMER, _C.NOT_FINISHED_IN_TIME}
)
_BANK_SOURCES: Final = frozenset({"gateway", "issuer_bank", "customer_psp", "network", "issuer"})


def _fits(cause: FailureCause, source: str) -> bool:
    if source == "customer":
        return cause in _ON_THE_CUSTOMERS_SIDE
    if source in _BANK_SOURCES:
        return cause not in _ON_THE_CUSTOMERS_SIDE
    return True


def diagnose_attempt(attempt: FailedAttempt) -> AttemptDiagnosis:
    """What Razorpay's documentation says about this failure. Missing fields become gaps."""
    method, reason = stated(attempt.method), stated(attempt.error_reason)
    source, step = stated(attempt.error_source), stated(attempt.error_step)
    # Without a method it could be a card, so the more careful page counts.
    known = (_CARDS.get(reason) if method in {"", "card"} else None) or REASONS.get(reason)
    gaps: list[Gap] = []
    if not reason:
        gaps.append(Gap.REASON_MISSING)
    elif known is None:
        gaps.append(Gap.REASON_NOT_DOCUMENTED)
    elif not known.causes:
        gaps.append(Gap.DOCUMENTATION_NAMES_NO_CAUSE)
    elif known.pages_disagree:
        gaps.append(Gap.DOCUMENTATION_DISAGREES)
    if not method:
        gaps.append(Gap.METHOD_MISSING)
    source_is_documented = source in SOURCES.get(method, _EVERYWHERE)
    if not source:
        gaps.append(Gap.SOURCE_MISSING)
    elif not source_is_documented:
        gaps.append(Gap.SOURCE_NOT_DOCUMENTED_FOR_METHOD)
    if not step:
        gaps.append(Gap.STEP_MISSING)
    elif method in STEPS and step not in STEPS[method]:
        gaps.append(Gap.STEP_NOT_DOCUMENTED_FOR_METHOD)

    causes = known.causes if known else ()
    if len(causes) > 1 and source and source_is_documented:
        causes = tuple(cause for cause in causes if _fits(cause, source)) or causes
    if len(causes) == 1:
        status = CauseStatus.DOCUMENTED
    else:
        status = CauseStatus.UNCERTAIN if causes else CauseStatus.CANNOT_BE_KNOWN
    return AttemptDiagnosis(
        attempt=attempt,
        status=status,
        possible_causes=causes,
        advice=known.advice if known else (),
        acts=source if source_is_documented and source else None,
        gaps=tuple(gaps),
        documents=known.documents if known else (),
    )


_CODES: Final = frozenset({"bad_request_error", "gateway_error", "server_error"})
_KNOWN_WORDS: Final = frozenset(
    {*REASONS, *_CARDS, *_CODES, *SOURCES}
    | {word for words in (*SOURCES.values(), *STEPS.values()) for word in words}
)


def is_documented_word(value: str) -> bool:
    """A word of the published pages. Anything else could be a name or a number of somebody."""
    return stated(value) in _KNOWN_WORDS


# Stored with every diagnosis. A change of the table or of a rule here needs a new one.
TABLE_VERSION: Final = "razorpay-2026-12-27"
