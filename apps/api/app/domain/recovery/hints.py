"""The one sentence that our pay page may add for a customer whose payment failed.

A hint needs two things that agree: exactly one documented cause, and Razorpay's own advice for
that very reason. A cause alone is not enough: too many wrong PINs are "wrong details" too, and
Razorpay says "try later" there (T-185). A cause that is only likely gives no hint, and neither
does a risk check. A hint changes no order, amount, time, permission, approval or message.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from app.domain.payments.diagnosis import AttemptDiagnosis, DocumentedStep, FailureCause
from app.domain.strategy.options import Hint, hint_of

# What the page can carry out, and its fixed words. Never a reason of the bank.
SENTENCES: Final[Mapping[Hint, str]] = MappingProxyType(
    {
        Hint.OTHER_METHOD: "You can also pay in another way.",
        Hint.CORRECT_DETAILS: "Please check the details you enter.",
    }
)
_ADVISED_AS: Final[Mapping[Hint, DocumentedStep]] = MappingProxyType(
    {
        Hint.OTHER_METHOD: DocumentedStep.OTHER_METHOD,
        Hint.CORRECT_DETAILS: DocumentedStep.CORRECT_DETAILS,
    }
)
# Razorpay advises another way to pay after a risk check. The owner wants no hint there (DEC-302).
_NEVER: Final = frozenset({FailureCause.RISK_CHECK})


def hint_for(failure: AttemptDiagnosis) -> Hint:
    """The hint for the newest failed try, or none."""
    cause = failure.documented_cause
    if cause is None or cause in _NEVER:
        return Hint.NONE
    hint = hint_of(cause.value)
    advised = _ADVISED_AS.get(hint)
    return hint if advised is not None and advised in failure.advice else Hint.NONE
