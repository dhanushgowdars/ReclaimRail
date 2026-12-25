"""Checkouts with a visible part and a hidden part. SYNTHETIC.

`Visible` is what a shop knows. `Hidden` is what is true and what will happen; only the simulated
world reads it. An approach never receives a `CommercialPurchase`.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Final

from app.simulation.commercial.assumptions import DEFAULTS, Cause, CommercialAssumptions
from app.simulation.luck import Luck
from app.simulation.purchases import AMOUNTS, ARRIVAL_MINUTES, METHODS, _dealt, _provider_id

DAY: Final = 1440.0
# A bank answers within ten minutes or Razorpay reports a failure.
NO_ANSWER_MINUTES: Final = 10.0
OTHER_METHOD: Final = {"upi": "card", "card": "upi", "netbanking": "upi", "wallet": "upi"}

# These names belong to protected or older sets of this project and are refused here.
_FOREIGN_SEEDS: Final = ("final", "after-ai", "build-", "development-", "timing-", "drand")


class Outcome(StrEnum):
    PAID = "paid"
    FAILED = "failed"
    ABANDONED = "abandoned"


class Leaving(StrEnum):
    DISTRACTED = "distracted"
    PRICE_OR_DOUBT = "price_or_doubt"
    NO_FITTING_METHOD = "no_fitting_method"


@dataclass(frozen=True, slots=True)
class ErrorFields:
    code: str
    reason: str
    source: str | None
    step: str | None


@dataclass(frozen=True, slots=True)
class Visible:
    number: int
    reference: str
    order_id: str
    amount_minor: int
    opened_at: float
    valid_until: float
    contact: str
    contact_allowed: bool


@dataclass(frozen=True, slots=True)
class Hidden:
    outcome: Outcome
    method: str
    cause: Cause | None
    error: ErrorFields | None
    leaving: Leaving | None
    # Minutes of the simulation, not durations.
    first_result_at: float | None
    cause_gone_at: float | None
    late_success_at: float | None
    money_left: bool
    own_try_at: float | None
    own_try_new_order: bool
    has_other_method: bool
    switches_unasked: bool
    switches_when_advised: bool
    available_from: int
    available_to: int
    gives_up_at: float
    shop_cancels_at: float | None
    returned_after: float | None


@dataclass(frozen=True, slots=True)
class CommercialPurchase:
    visible: Visible
    hidden: Hidden

    @property
    def group(self) -> str:
        """For the report only: the cause, or how the checkout went."""
        return self.hidden.cause.value if self.hidden.cause else self.hidden.outcome.value


@dataclass(frozen=True, slots=True)
class MethodOutage:
    method: str
    starts_at: float
    ends_at: float


@dataclass(frozen=True, slots=True)
class CommercialSet:
    seed: str
    purchases: tuple[CommercialPurchase, ...]
    outage: MethodOutage


_BAD: Final = "BAD_REQUEST_ERROR"
_GATEWAY: Final = "GATEWAY_ERROR"
_PIN: Final = "payment_authentication"
_BANK: Final = "payment_authorization"
# What Razorpay would send for each cause and method: reasons and sources from its published
# pages (`error_catalog.py`). Which cause produces which reason is our assumption.
_ERRORS: Final[Mapping[Cause, Mapping[str, tuple[ErrorFields, ...]]]] = {
    Cause.WRONG_DETAILS: {
        "upi": (ErrorFields(_BAD, "incorrect_pin", "customer", _PIN),),
        "card": (
            ErrorFields(_BAD, "incorrect_otp", "customer", _PIN),
            ErrorFields(_BAD, "incorrect_cvv", "customer", _PIN),
        ),
        "netbanking": (ErrorFields(_BAD, "authentication_failed", "customer", _PIN),),
    },
    Cause.INSUFFICIENT_FUNDS: {
        "": (ErrorFields(_BAD, "insufficient_funds", "customer", _BANK),),
    },
    Cause.LIMIT_REACHED: {
        "upi": (ErrorFields(_BAD, "transaction_frequency_limit_exceeded", "customer", _BANK),),
        "": (ErrorFields(_BAD, "transaction_daily_limit_exceeded", "customer", _BANK),),
    },
    Cause.DECLINED_BY_BANK: {
        "card": (
            ErrorFields(_GATEWAY, "card_declined", "issuer_bank", _BANK),
            ErrorFields(_BAD, "payment_risk_check_failed", "issuer_bank", _BANK),
        ),
        "": (ErrorFields(_GATEWAY, "payment_declined", "issuer_bank", _BANK),),
    },
    Cause.INSTRUMENT_UNUSABLE: {
        "card": (
            ErrorFields(_BAD, "card_expired", "customer", _BANK),
            ErrorFields(_BAD, "debit_instrument_blocked", "issuer_bank", _BANK),
        ),
        "upi": (ErrorFields(_BAD, "transaction_on_vpa_restricted", "customer", _BANK),),
        "netbanking": (ErrorFields(_BAD, "user_not_registered_for_netbanking", "customer", _PIN),),
    },
    Cause.CANCELLED: {"": (ErrorFields(_BAD, "payment_cancelled", "customer", _PIN),)},
    Cause.NO_BANK_ANSWER: {
        "": (
            ErrorFields(_GATEWAY, "payment_timed_out", "gateway", _BANK),
            ErrorFields(_BAD, "payment_timed_out", None, None),
            ErrorFields(_GATEWAY, "gateway_technical_error", "gateway", _BANK),
        ),
    },
    Cause.OUTAGE: {"": (ErrorFields(_GATEWAY, "bank_not_available", "gateway", _BANK),)},
}


def error_of(
    luck: Luck, number: int, cause: Cause, method: str, a: CommercialAssumptions
) -> ErrorFields:
    """The fields of a failed payment, for the first and for every later attempt."""
    options = _ERRORS[cause].get(method) or _ERRORS[cause][""]
    error = options[int(luck.number(number, "which error") * len(options))]
    if method == "upi" and error.step == _BANK:
        # Razorpay lists no authorization step for UPI.
        error = replace(error, step="payment_response")
    if luck.happens(a.reason_is_vague, number, "vague reason"):
        reason = (
            "payment_failed" if luck.happens(0.5, number, "which vague") else "payment_declined"
        )
        # The code stays: a bank without an answer is still reported as a gateway error.
        error = ErrorFields(error.code, reason, error.source, error.step)
    if luck.happens(a.fields_missing, number, "fields missing"):
        error = ErrorFields(error.code, error.reason, None, None)
    return error


def _pick(number: float, options: tuple[tuple[Any, ...], ...]) -> tuple[Any, ...]:
    """The option whose share contains the number. Each option starts with its share."""
    for option in options:
        if number < option[0]:
            return option
        number -= option[0]
    return options[-1]


def _gone_at(
    luck: Luck,
    number: int,
    cause: Cause,
    failed_at: float,
    outage: MethodOutage,
    a: CommercialAssumptions,
) -> float | None:
    clears = a.causes[cause].clears
    if clears == "never":
        return None
    if clears == "at_once":
        return failed_at
    if clears == "next_day":
        return (failed_at // DAY + 1) * DAY
    if clears == "outage_ends":
        return outage.ends_at
    assert not isinstance(clears, str)
    return failed_at + luck.minutes((clears,), number, "cause gone")


def build_commercial(seed: str, size: int, a: CommercialAssumptions = DEFAULTS) -> CommercialSet:
    """The same seed and assumptions always give the same checkouts."""
    if seed.casefold().startswith(_FOREIGN_SEEDS):
        raise ValueError(f"The seed '{seed}' belongs to another part of the project")
    luck = Luck(f"commercial/{seed}")
    outcomes, causes = tuple(Outcome), tuple(Cause)
    outcome_of = _dealt(luck, "outcome", size, (a.pays_first_try, a.fails, a.abandons))
    amount_of = _dealt(luck, "amount band", size, tuple(share for share, *_ in AMOUNTS))
    method_of = _dealt(luck, "method", size, tuple(share for _, share in METHODS))
    failures = [i for i in range(size) if outcomes[outcome_of[i]] is Outcome.FAILED]
    dealt = _dealt(luck, "cause", len(failures), tuple(a.causes[c].share for c in causes))
    cause_of = {number: causes[index] for number, index in zip(failures, dealt, strict=True)}
    left = [i for i in range(size) if outcomes[outcome_of[i]] is Outcome.ABANDONED]
    dealt = _dealt(luck, "leaving", len(left), tuple(share for share, _ in a.leaving_reasons))
    leaving_of = {number: tuple(Leaving)[index] for number, index in zip(left, dealt, strict=True)}
    outage_method = METHODS[0][0] if luck.happens(0.8, "outage method") else METHODS[2][0]
    starts = luck.between(0, ARRIVAL_MINUTES - a.outage_minutes[1], "outage start")
    outage = MethodOutage(
        outage_method, starts, starts + luck.between(*a.outage_minutes, "outage length")
    )

    purchases = []
    for number in range(size):
        cause = cause_of.get(number)
        outcome = outcomes[outcome_of[number]]
        opened = (
            luck.between(outage.starts_at, outage.ends_at, number, "opened")
            if cause is Cause.OUTAGE
            else luck.between(0, ARRIVAL_MINUTES, number, "opened")
        )
        method = outage.method if cause is Cause.OUTAGE else METHODS[method_of[number]][0]
        waits = NO_ANSWER_MINUTES if cause is Cause.NO_BANK_ANSWER else 1.0
        result_at = None if outcome is Outcome.ABANDONED else opened + waits
        began = opened if result_at is None else result_at
        profile = a.causes[cause] if cause else None
        money_left = profile is not None and luck.happens(profile.money_left, number, "money left")
        late = (
            profile is not None
            and money_left
            and luck.happens(
                min(1.0, profile.late_success * a.late_success_factor / profile.money_left),
                number,
                "late success",
            )
        )
        comes_back = {
            Outcome.PAID: 0.0,
            Outcome.FAILED: a.comes_back_after_failure,
            Outcome.ABANDONED: a.comes_back_after_leaving,
        }[outcome]
        own_try = (
            began + luck.minutes(a.own_retry_delay, number, "own delay")
            if luck.happens(comes_back, number, "comes back")
            else None
        )
        patience = luck.minutes(a.patience, number, "patience")
        _, from_hour, to_hour = _pick(luck.number(number, "hours"), a.available_hours)
        _, valid = _pick(luck.number(number, "valid"), a.valid_minutes)
        _, low, high = AMOUNTS[amount_of[number]]
        purchases.append(
            CommercialPurchase(
                Visible(
                    number=number,
                    reference=f"SIM-{seed}-{number:03d}",
                    order_id=_provider_id("order", luck.seed, number),
                    amount_minor=int(luck.between(low, high, number, "amount")) // 100 * 100,
                    opened_at=opened,
                    valid_until=opened + valid,
                    contact=f"+9100{int(luck.number(number, 'contact') * 1e4):04d}{number:04d}",
                    contact_allowed=luck.happens(a.contact_allowed, number, "allowed"),
                ),
                Hidden(
                    outcome=outcome,
                    method=method,
                    cause=cause,
                    error=error_of(luck, number, cause, method, a) if cause else None,
                    leaving=leaving_of.get(number),
                    first_result_at=result_at,
                    cause_gone_at=(
                        _gone_at(luck, number, cause, began, outage, a) if cause else None
                    ),
                    late_success_at=(
                        began + luck.minutes(a.late_success_delay, number, "late delay")
                        if late
                        else None
                    ),
                    money_left=money_left,
                    own_try_at=own_try,
                    own_try_new_order=luck.happens(a.own_retry_new_order, number, "new order"),
                    has_other_method=luck.happens(a.has_other_method, number, "other method"),
                    switches_unasked=luck.happens(a.switches_unasked, number, "switches"),
                    # The same number, so advice never makes somebody less willing to change.
                    switches_when_advised=luck.happens(
                        max(a.switches_when_advised, a.switches_unasked), number, "switches"
                    ),
                    available_from=from_hour,
                    available_to=to_hour,
                    # Someone who comes back still wants the purchase at that moment.
                    gives_up_at=max(began + patience, (own_try or 0) + 5),
                    shop_cancels_at=(
                        opened + luck.minutes((a.cancel_delay,), number, "cancel delay")
                        if luck.happens(a.shop_cancels, number, "shop cancels")
                        else None
                    ),
                    returned_after=(
                        luck.minutes((a.return_delay,), number, "return delay")
                        if luck.happens(a.returns_purchase, number, "returned")
                        else None
                    ),
                ),
            )
        )
    return CommercialSet(seed, tuple(purchases), outage)
