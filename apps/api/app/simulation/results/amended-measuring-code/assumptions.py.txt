"""Every number the simulation takes as given, with where it comes from.

This is the only place for these values. `docs/product/MEASUREMENT-PLAN.md` shows the
same table and a test keeps the two equal. "Assumption" means no public source was
found, so the value is a judgement and not a fact about real customers.
"""

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Final

ASSUMPTION: Final = "assumption"

# (share of cases, from minutes, to minutes)
Band = tuple[float, float, float]


def _value(default: Any, meaning: str, source: str = ASSUMPTION) -> Any:
    return field(default=default, metadata={"meaning": meaning, "source": source})


@dataclass(frozen=True, slots=True)
class Assumptions:
    # Failures
    clear_failure_share: float = _value(
        0.65, "failures where no money moved (wrong PIN, low balance, declined)"
    )
    uncertain_failure_share: float = _value(
        0.25,
        "failures with no clear answer from the bank",
        "assumption, set high on purpose: NPCI figures reported for October 2026 put technical "
        "declines near 4% of all UPI declines, too few to study. Results are also shown "
        "re-weighted to 4%",
    )
    outage_failure_share: float = _value(0.10, "failures during one bank or UPI outage")
    outage_minutes: tuple[float, float] = _value((120, 240), "length of the outage")
    outage_noticed_after_minutes: float = _value(15, "time until the outage is noticed or cleared")
    clear_late_success: float = _value(0.01, "clear failures that turn out paid after all")
    uncertain_late_success: float = _value(0.35, "uncertain failures that succeed later")
    outage_late_success: float = _value(0.15, "outage failures that succeed later")
    late_success_delay: tuple[Band, ...] = _value(
        ((0.50, 2, 30), (0.30, 30, 360), (0.15, 360, 1440), (0.05, 1440, 4320)),
        "minutes until a late success",
        "Razorpay docs: it keeps asking the bank for up to 3 days. The shares are an assumption",
    )

    # Customers
    pays_again_unasked: float = _value(
        0.35,
        "customers who come back and try again without any message",
        "assumption; Razorpay's blog says automated retries recover 15-20% of failures",
    )
    own_retry_delay: tuple[Band, ...] = _value(
        ((0.60, 1, 10), (0.25, 10, 120), (0.15, 120, 1440)), "minutes until that own retry"
    )
    own_retry_succeeds: float = _value(0.80, "own retries that go through")
    own_retry_new_order: float = _value(0.30, "own retries that start a new Razorpay order")
    patience: tuple[Band, ...] = _value(
        ((0.25, 15, 60), (0.30, 60, 360), (0.25, 360, 1440), (0.20, 1440, 7200)),
        "minutes until the customer no longer wants the purchase",
    )
    contact_allowed: float = _value(0.75, "customers who agreed to be contacted")
    responds_to_message: tuple[float, ...] = _value(
        (0.35, 0.15, 0.08), "chance to open the link after the 1st, 2nd and 3rd message"
    )
    response_delay: tuple[Band, ...] = _value(
        ((0.50, 1, 15), (0.30, 15, 120), (0.20, 120, 720)), "minutes from message to opening it"
    )
    extra_message_annoys: float = _value(
        0.10, "chance that each message after the first makes the customer leave"
    )
    link_payment_fails: float = _value(0.10, "link payments that fail")
    link_payment_fails_in_outage: float = _value(
        0.40, "the same during an outage of the customer's method (other methods still work)"
    )
    link_payment_retried: float = _value(0.50, "failed link payments tried once more")
    pays_twice_after_own_payment: float = _value(
        0.10, "customers who paid themselves, open the link anyway and pay again"
    )
    pays_twice_unaware: float = _value(
        0.60, "the same when the first payment succeeded late, less than 2 hours ago"
    )
    pays_twice_informed: float = _value(
        0.25, "the same when it succeeded late, more than 2 hours ago"
    )
    returns_purchase: float = _value(0.05, "paid purchases later returned and refunded")
    return_delay: Band = _value((1.0, 1440, 5760), "minutes until that refund")

    # Technical trouble
    webhook_delay: tuple[Band, ...] = _value(
        ((0.90, 0.02, 0.5), (0.08, 1, 30), (0.02, 60, 360)),
        "minutes until a webhook arrives, so some arrive in the wrong order",
        "Razorpay docs: delivery is repeated for 24 hours and order is not promised. "
        "The shares are an assumption",
    )
    webhook_repeated: float = _value(
        0.10, "webhooks delivered twice", "Razorpay docs say it happens; the share is an assumption"
    )
    create_answer_lost: float = _value(0.05, "new links whose confirmation never arrives")
    create_request_lost: float = _value(0.03, "link requests that never reach Razorpay")
    search_blind_minutes: float = _value(5, "time a link with a lost answer cannot be found")
    crash_after_create: float = _value(0.03, "new links after which our own process dies")
    crash_minutes: float = _value(10, "time until the process runs again")
    message_fails: float = _value(0.02, "messages Razorpay refuses to send")

    # Money
    payment_fee: float = _value(
        0.0236,
        "fee on every payment, also on one that is refunded",
        "Razorpay pricing: 2% plus 18% GST; docs: fee and GST are not returned on a refund",
    )
    message_cost_minor: int = _value(25, "one SMS, in paise")
    person_cost_minor_per_minute: int = _value(500, "a support person's time (Rs 300 an hour)")
    approval_minutes: float = _value(2, "person time for one approval")
    check_minutes: float = _value(5, "person time for one unclear link or stuck case")
    double_payment_minutes: float = _value(10, "person time to refund a reported double payment")
    complaint_cost_minor: int = _value(
        15_000, "extra cost when the customer has to complain about a double payment"
    )
    complaint_delay: Band = _value((1.0, 1440, 4320), "minutes until that complaint")

    # The person on duty
    working_hours: tuple[int, int] = _value((9, 21), "hours when a person answers (India time)")
    person_answers: tuple[float, float] = _value((5, 40), "minutes until a person acts")


DEFAULT_ASSUMPTIONS: Final = Assumptions()
SMALL_UNCERTAIN_SHARE: Final = 0.04


def _shown(value: Any) -> str:
    if isinstance(value, float) and value < 1:
        return f"{value * 100:g}%"
    if isinstance(value, tuple) and value and isinstance(value[0], tuple):
        return "; ".join(f"{share * 100:g}%: {low:g} to {high:g}" for share, low, high in value)
    if isinstance(value, tuple) and len(value) == 3 and value[0] == 1.0:
        return f"{value[1]:g} to {value[2]:g}"
    if isinstance(value, tuple) and all(isinstance(item, float) for item in value):
        return ", ".join(f"{item * 100:g}%" for item in value)
    if isinstance(value, tuple):
        return " to ".join(f"{item:g}" for item in value)
    return f"{value:,}" if isinstance(value, int) else f"{value:g}"


def assumptions_table(assumptions: Assumptions = DEFAULT_ASSUMPTIONS) -> str:
    rows = ["| Name | Value | Meaning | Source |", "| --- | --- | --- | --- |"]
    for item in fields(assumptions):
        rows.append(
            f"| `{item.name}` | {_shown(getattr(assumptions, item.name))} "
            f"| {item.metadata['meaning']} | {item.metadata['source']} |"
        )
    return "\n".join(rows)


def assumptions_as_dict(assumptions: Assumptions = DEFAULT_ASSUMPTIONS) -> dict[str, Any]:
    return asdict(assumptions)
