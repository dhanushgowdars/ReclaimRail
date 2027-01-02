"""The groups of ``HOLD-24-HOURS.md``, counted in the saved logs. It simulates nothing.

Run: ``python -m studies.incremental_value.hold``
"""

from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Final

from app.simulation.commercial.purchases import ErrorFields
from app.simulation.commercial.runner import NOTHING
from studies.commercial_effect.design import FAST_ORDER, NEW_RULES, TODAYS_RULES
from studies.incremental_value.build import Saved, _clear

# An exact answer "no" of a bank, an app or a check, before or instead of a debit.
EXACT_NO: Final = frozenset(
    {
        "card_declined",
        "card_expired",
        "debit_instrument_blocked",
        "incorrect_cvv",
        "incorrect_otp",
        "payment_risk_check_failed",
        "transaction_daily_limit_exceeded",
        "transaction_frequency_limit_exceeded",
        "transaction_on_vpa_restricted",
        "user_not_registered_for_netbanking",
    }
)
STOPPED: Final = frozenset({"authentication_failed", "payment_cancelled"})
NO_ANSWER: Final = frozenset({"bank_not_available", "gateway_technical_error", "payment_timed_out"})
VAGUE: Final = frozenset({"payment_declined", "payment_failed"})


def group_of(error: ErrorFields) -> str:
    """A to E in the document. An unexpected reason is an error, never a silent group."""
    reason, source = error.reason, error.source
    if reason in EXACT_NO:
        return "A"
    if reason == "payment_declined" and source in {"customer", "issuer_bank"}:
        return "B"
    if reason in STOPPED:
        return "C"
    if reason in NO_ANSWER or (reason in VAGUE and source == "gateway"):
        return "E"
    if reason in VAGUE:
        return "D"
    raise ValueError(f"No group for {reason}")


def count(saved: Saved) -> Mapping[str, Counter[str]]:
    """Unclear failures of customers who may be written to, and who bought in which arm."""
    found: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for number, item in saved.each():
        hidden, index = item.hidden, item.visible.number
        if hidden.cause is None or not item.visible.contact_allowed or _clear(item):
            continue
        if hidden.error is None:
            raise ValueError("A failure without an error")
        group = found[group_of(hidden.error)]
        group["customers"] += 1
        group["late"] += hidden.late_success_at is not None
        if saved.cases[NOTHING][number][index]["sales"]:
            continue
        group["need help"] += 1
        for arm in (TODAYS_RULES, NEW_RULES, FAST_ORDER):
            group[arm] += saved.cases[arm][number][index]["sales"]
    return dict(found)


def row(name: str, group: Counter[str]) -> str:
    parts = ("customers", "late", "need help", TODAYS_RULES, NEW_RULES, FAST_ORDER)
    return " | ".join((f"| {name}", *(str(group[part]) for part in parts))) + " |"


if __name__ == "__main__":
    for name, group in sorted(count(Saved()).items()):
        print(row(name, group))
