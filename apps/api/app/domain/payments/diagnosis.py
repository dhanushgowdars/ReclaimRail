"""Why a payment failed: what is documented, what is only possible, what nobody can know.

Three things are kept apart and never merged:

1. ``AttemptDiagnosis.documented_cause``: the provider's documentation names one cause.
2. ``AttemptDiagnosis.possible_causes`` with a status other than ``DOCUMENTED``: several causes
   fit, or none can be named. That is a hypothesis or a gap, never a fact.
3. ``FinancialFacts``: whether money moved. It comes from the payment truth and is only carried
   along. A diagnosis never sets, changes or shortens it.

A cause, however well documented, never says that a payment cannot succeed later. The wait after
a failure is decided by ``failures.FailurePolicy`` alone. Provider-neutral: the table of a
provider lives with its integration.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from app.domain.payments.failures import FailureClass
from app.domain.payments.state_machine import PaymentState


class FailureCause(StrEnum):
    WRONG_DETAILS = "wrong_details"
    INSUFFICIENT_FUNDS = "insufficient_funds"
    LIMIT_REACHED = "limit_reached"
    INSTRUMENT_UNUSABLE = "instrument_unusable"
    DECLINED_BY_BANK = "declined_by_bank"
    RISK_CHECK = "risk_check"
    CANCELLED_BY_CUSTOMER = "cancelled_by_customer"
    NOT_FINISHED_IN_TIME = "not_finished_in_time"
    NO_BANK_ANSWER = "no_bank_answer"
    BANK_OR_APP_DOWN = "bank_or_app_down"
    PROVIDER_PROBLEM = "provider_problem"
    SHOP_SETUP = "shop_setup"
    ORDER_ALREADY_PAID = "order_already_paid"


CAUSE_MEANINGS: Final[Mapping[FailureCause, str]] = MappingProxyType(
    {
        FailureCause.WRONG_DETAILS: "the customer typed or gave something wrong",
        FailureCause.INSUFFICIENT_FUNDS: "the account or card does not have the money",
        FailureCause.LIMIT_REACHED: "a limit of amount or number of payments was reached",
        FailureCause.INSTRUMENT_UNUSABLE: "the card, account or app cannot be used for this",
        FailureCause.DECLINED_BY_BANK: "the customer's bank refused, without a more exact cause",
        FailureCause.RISK_CHECK: "refused by a check for risk or fraud",
        FailureCause.CANCELLED_BY_CUSTOMER: "the customer stopped it",
        FailureCause.NOT_FINISHED_IN_TIME: "the customer did not finish in time",
        FailureCause.NO_BANK_ANSWER: "no answer came from the bank or network",
        FailureCause.BANK_OR_APP_DOWN: "the bank, wallet or UPI app had a technical problem",
        FailureCause.PROVIDER_PROBLEM: "a technical problem at the payment provider",
        FailureCause.SHOP_SETUP: "the shop's request, settings or account are the problem",
        FailureCause.ORDER_ALREADY_PAID: "the order has a successful payment already",
    }
)


class CauseStatus(StrEnum):
    # The documentation of the provider names exactly one cause.
    DOCUMENTED = "documented"
    # The documentation names several, or our records contradict each other.
    UNCERTAIN = "uncertain"
    # The provider itself says that it got no cause, or we do not know the reason.
    CANNOT_BE_KNOWN = "cannot_be_known"


class DocumentedStep(StrEnum):
    """What the provider's documentation advises. Advice, not permission."""

    TRY_AGAIN = "try_again"
    CORRECT_DETAILS = "correct_details"
    OTHER_METHOD = "other_method"
    TRY_LATER = "try_later"
    ASK_BANK = "ask_bank"
    SHOP_CORRECTS = "shop_corrects"
    CONTACT_PROVIDER = "contact_provider"
    DO_NOT_COLLECT = "do_not_collect"


class Gap(StrEnum):
    """What is missing or does not fit. A gap never makes us less careful."""

    REASON_MISSING = "reason_missing"
    REASON_NOT_DOCUMENTED = "reason_not_documented"
    DOCUMENTATION_NAMES_NO_CAUSE = "documentation_names_no_cause"
    DOCUMENTATION_DISAGREES = "documentation_disagrees"
    SOURCE_MISSING = "source_missing"
    SOURCE_NOT_DOCUMENTED_FOR_METHOD = "source_not_documented_for_method"
    STEP_MISSING = "step_missing"
    STEP_NOT_DOCUMENTED_FOR_METHOD = "step_not_documented_for_method"
    METHOD_MISSING = "method_missing"
    # Two verified reports of the same attempt say different things.
    REPORTS_DISAGREE = "reports_disagree"


# What providers write into a field that they leave empty.
_NOTHING: Final = frozenset({"na", "n/a", "null", "none"})


def stated(value: str | None) -> str:
    """The provider's word in one spelling, or an empty text when it says nothing."""
    word = (value or "").strip().casefold()
    return "" if word in _NOTHING else word


@dataclass(frozen=True, slots=True)
class FailedAttempt:
    """The provider's own words about one failed attempt. ``label`` is ours, never a contact."""

    label: str
    failed_at: datetime
    method: str | None = None
    error_code: str | None = None
    error_reason: str | None = None
    error_source: str | None = None
    error_step: str | None = None
    # When the customer tried, if that is known. A slow failure can come after a newer try.
    tried_at: datetime | None = None

    @property
    def moment(self) -> datetime:
        return self.tried_at or self.failed_at


@dataclass(frozen=True, slots=True)
class AttemptDiagnosis:
    attempt: FailedAttempt
    status: CauseStatus
    possible_causes: tuple[FailureCause, ...]
    advice: tuple[DocumentedStep, ...] = ()
    # Who must act according to the provider ("customer", "issuer_bank", ...). None: not said.
    acts: str | None = None
    gaps: tuple[Gap, ...] = ()
    # Where the statement can be read. Empty when there is no such statement.
    documents: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        one = len(self.possible_causes) == 1
        # A single cause stays uncertain only when another report of the same try contradicts it.
        contradicted = (
            self.status is CauseStatus.UNCERTAIN and Gap.REPORTS_DISAGREE in self.gaps and one
        )
        if (self.status is CauseStatus.DOCUMENTED) != one and not contradicted:
            raise ValueError("Exactly one cause is documented, or the cause is not certain")
        if self.status is CauseStatus.DOCUMENTED and not self.documents:
            raise ValueError("A documented cause names its document")
        if self.status is CauseStatus.CANNOT_BE_KNOWN and self.possible_causes:
            raise ValueError("An unknown cause names none")

    @property
    def documented_cause(self) -> FailureCause | None:
        return self.possible_causes[0] if self.status is CauseStatus.DOCUMENTED else None


@dataclass(frozen=True, slots=True)
class FinancialFacts:
    """Copied from the payment truth and the failure policy by the caller. Read only."""

    state: PaymentState
    truth_version: int | None
    # How careful the policy is after this failure. Not a statement about the cause.
    failure_class: FailureClass | None


@dataclass(frozen=True, slots=True)
class History:
    """What the attempts of one purchase show together. Counted, not guessed."""

    attempts: int
    methods: tuple[str, ...]
    # The newest reason came this many times in a row, with the same method.
    same_failure_in_a_row: int
    switched_method: bool
    minutes_between: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class PurchaseDiagnosis:
    """One diagnosis for each failed attempt, oldest first, and the facts beside them."""

    attempts: tuple[AttemptDiagnosis, ...]
    history: History
    money: FinancialFacts | None

    @property
    def newest(self) -> AttemptDiagnosis:
        return self.attempts[-1]

    @property
    def explained(self) -> bool:
        """Every attempt has a documented cause. It says nothing about the money."""
        return all(item.status is CauseStatus.DOCUMENTED for item in self.attempts)


def _history(attempts: Sequence[FailedAttempt]) -> History:
    newest = attempts[-1]
    in_a_row = 0
    for attempt in reversed(attempts):
        if (attempt.method, attempt.error_reason) != (newest.method, newest.error_reason):
            break
        in_a_row += 1
    methods = tuple(dict.fromkeys(item.method for item in attempts if item.method))
    return History(
        attempts=len(attempts),
        methods=methods,
        same_failure_in_a_row=in_a_row,
        switched_method=len(methods) > 1,
        minutes_between=tuple(
            (later.moment - earlier.moment).total_seconds() / 60
            for earlier, later in zip(attempts, attempts[1:], strict=False)
        ),
    )


def diagnose_purchase(
    diagnoses: Sequence[AttemptDiagnosis], *, money: FinancialFacts | None = None
) -> PurchaseDiagnosis:
    if not diagnoses:
        raise ValueError("Without a failed attempt there is nothing to diagnose")
    ordered = tuple(sorted(diagnoses, key=lambda item: item.attempt.moment))
    return PurchaseDiagnosis(ordered, _history([item.attempt for item in ordered]), money)
