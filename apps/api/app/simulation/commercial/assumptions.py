"""Every number the commercial simulation takes as given.

SYNTHETIC. "assumption" means that no public source was found. Such a value has a range, and
`sensitivity` plays both ends of it. Change values with a JSON file (`load`), never in the code of
a run: the hash of all values is saved with every result.
"""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from app.simulation.assumptions import Band
from app.simulation.runner import digest

ASSUMPTION: Final = "assumption"
M1: Final = "SAME-ORDER-PROOF.md, Test Mode, 25 December 2026"
LATE: Final = "https://razorpay.com/docs/payments/payments/late-authorisation.md"
REFUNDS: Final = "https://razorpay.com/docs/payments/refunds/auto-refunds.md"

# Every other number with a decimal point is a chance between 0 and 1.
NOT_A_CHANCE: Final = frozenset({"late_success_factor", "natural_mix"})


class Cause(StrEnum):
    """What really happened. Hidden: an approach sees only the fields Razorpay sends."""

    WRONG_DETAILS = "wrong_details"
    INSUFFICIENT_FUNDS = "insufficient_funds"
    LIMIT_REACHED = "limit_reached"
    DECLINED_BY_BANK = "declined_by_bank"
    INSTRUMENT_UNUSABLE = "instrument_unusable"
    CANCELLED = "cancelled"
    NO_BANK_ANSWER = "no_bank_answer"
    OUTAGE = "outage"


@dataclass(frozen=True, slots=True)
class CauseProfile:
    share: float
    # Chance that the same method works: before the cause is gone, and after.
    same_method: float
    same_method_later: float
    other_method: float
    # When the cause is gone: "never", "at_once", "next_day", "outage_ends", or minutes.
    clears: str | Band
    late_success: float
    # The bank took the money although nobody confirmed it. A late success always implies it.
    money_left: float


CAUSES: Final[Mapping[Cause, CauseProfile]] = {
    Cause.WRONG_DETAILS: CauseProfile(0.15, 0.85, 0.85, 0.90, "at_once", 0.002, 0.002),
    Cause.INSUFFICIENT_FUNDS: CauseProfile(0.17, 0.08, 0.80, 0.55, (1.0, 1440, 7200), 0.002, 0.002),
    Cause.LIMIT_REACHED: CauseProfile(0.08, 0.03, 0.90, 0.85, "next_day", 0.002, 0.002),
    Cause.DECLINED_BY_BANK: CauseProfile(0.20, 0.15, 0.15, 0.80, "never", 0.003, 0.003),
    Cause.INSTRUMENT_UNUSABLE: CauseProfile(0.05, 0.02, 0.02, 0.85, "never", 0.0, 0.0),
    Cause.CANCELLED: CauseProfile(0.15, 0.90, 0.90, 0.90, "at_once", 0.01, 0.01),
    Cause.NO_BANK_ANSWER: CauseProfile(0.12, 0.75, 0.75, 0.90, "at_once", 0.15, 0.35),
    Cause.OUTAGE: CauseProfile(0.08, 0.05, 0.85, 0.85, "outage_ends", 0.05, 0.10),
}


def _v(
    default: Any,
    meaning: str,
    source: str = ASSUMPTION,
    *,
    low: Any = None,
    high: Any = None,
) -> Any:
    return field(
        default=default, metadata={"meaning": meaning, "source": source, "low": low, "high": high}
    )


@dataclass(frozen=True, slots=True)
class CommercialAssumptions:
    # ---- who comes to the checkout. Failures are too common on purpose: rare ones teach nothing
    pays_first_try: float = _v(0.30, "checkouts paid at the first try (study mix)")
    fails: float = _v(0.50, "checkouts whose payment fails (study mix)")
    abandons: float = _v(0.20, "checkouts nobody tries to pay (study mix)")
    natural_mix: tuple[float, float, float] = _v(
        (0.70, 0.20, 0.10), "the same three shares in a real shop, for the re-weighted result"
    )
    reason_is_vague: float = _v(
        0.30,
        "failures shown only as `payment_failed` or `payment_declined`, whatever the cause",
        "assumption; the error list says that Razorpay may get no specific code",
        low=0.10,
        high=0.60,
    )
    fields_missing: float = _v(0.15, "failures without source and step", low=0.0, high=0.50)
    late_success_factor: float = _v(
        1.0,
        "multiplies every late success; at 1 about 2.5% of failures succeed late",
        f"{LATE}: below 0.5% of all payments. One failure in five payments gives at most 2.5%",
        low=0.0,
        high=3.0,
    )
    late_success_delay: tuple[Band, ...] = _v(
        ((0.50, 2, 30), (0.30, 30, 360), (0.15, 360, 1440), (0.05, 1440, 4320)),
        "minutes until a late success",
        f"{LATE}: up to 3 days. The shares are an assumption",
    )
    outage_minutes: tuple[float, float] = _v((120, 360), "length of the outage")
    outage_noticed_after: float = _v(15, "minutes until the outage is noticed or cleared")

    # ---- the customer
    comes_back_after_failure: float = _v(
        0.35, "customers who try again without a message", low=0.15, high=0.55
    )
    comes_back_after_leaving: float = _v(
        0.15, "the same after an abandoned checkout", low=0.05, high=0.35
    )
    own_retry_delay: tuple[Band, ...] = _v(
        ((0.60, 1, 10), (0.25, 10, 120), (0.15, 120, 1440)), "minutes until that own try"
    )
    own_retry_new_order: float = _v(
        0.30, "own tries for which the shop makes a new order", low=0.0, high=0.80
    )
    patience: tuple[Band, ...] = _v(
        ((0.25, 15, 60), (0.30, 60, 360), (0.25, 360, 1440), (0.20, 1440, 7200)),
        "minutes until the customer no longer wants the purchase",
        low=((0.50, 15, 60), (0.30, 60, 360), (0.15, 360, 1440), (0.05, 1440, 7200)),
        high=((0.05, 15, 60), (0.15, 60, 360), (0.30, 360, 1440), (0.50, 1440, 7200)),
    )
    has_other_method: float = _v(
        0.75, "customers who could also pay with another method", low=0.40, high=0.95
    )
    switches_unasked: float = _v(
        0.35, "customers with another method who change it by themselves", low=0.10, high=0.70
    )
    switches_when_advised: float = _v(
        0.65, "the same when the message suggests it", low=0.35, high=0.85
    )
    tries_again_at_once: float = _v(0.40, "failed recovery payments tried once more")
    contact_allowed: float = _v(0.75, "customers who agreed to be contacted")
    available_hours: tuple[tuple[float, int, int], ...] = _v(
        ((0.30, 0, 24), (0.25, 9, 17), (0.45, 18, 23)),
        "share of customers, and the hours in which they look at a message (India time)",
    )
    reads_later: float = _v(
        0.50,
        "messages outside these hours that are still opened in the next ones",
        low=0.20,
        high=1.0,
    )
    responds_after_failure: float = _v(
        0.35, "chance to act on the first message after a failure", low=0.10, high=0.50
    )
    responds_after_leaving: float = _v(
        0.12,
        "the same after an abandoned checkout",
        "assumption; Cashfree claims up to 4% recovered (its own number)",
        low=0.03,
        high=0.25,
    )
    second_message_factor: float = _v(0.45, "the second message compared with the first")
    response_delay: tuple[Band, ...] = _v(
        ((0.50, 1, 15), (0.30, 15, 120), (0.20, 120, 720)), "minutes from reading to acting"
    )
    second_message_annoys: float = _v(
        0.10, "second messages that make the customer leave", low=0.0, high=0.30
    )
    early_reminder_minutes: float = _v(60, "a reminder after leaving counts as early before this")
    early_reminder_annoys: float = _v(
        0.15,
        "early reminders after leaving that make the customer leave for good",
        "direction: Li et al., Journal of Marketing 2021, early cart reminders lowered "
        "purchases. The size is an assumption",
        low=0.0,
        high=0.40,
    )
    # Why a checkout was left, and what a reminder can do about it.
    leaving_reasons: tuple[tuple[float, float], ...] = _v(
        ((0.35, 1.0), (0.40, 0.15), (0.25, 0.50)),
        "distracted, price or doubt, no fitting method: share, and how far a message helps",
    )
    leaving_payment_works: float = _v(0.88, "payments that work after an abandoned checkout")
    large_amount_minor: int = _v(1_000_000, "a large amount, in paise")
    large_amount_factor: float = _v(
        0.85, "how much less often a payment of a large amount works", low=0.60, high=1.0
    )
    returns_purchase: float = _v(0.05, "paid purchases later returned and refunded")
    return_delay: Band = _v((1.0, 1440, 5760), "minutes until that return")

    # ---- paying twice
    pays_twice_unaware: float = _v(
        0.60, "customers who pay a link although the first payment succeeded within 2 hours"
    )
    pays_twice_informed: float = _v(0.25, "the same after more than 2 hours")
    pays_twice_after_own: float = _v(0.10, "customers who paid themselves and pay a link too")
    same_order_lets_second_through: float = _v(
        0.0,
        "second payments that are captured although the order is paid",
        f"Razorpay's Orders page says never; {M1}: refused in the one try. Not proven for live "
        "payments, so the high end assumes 2%",
        low=0.0,
        high=0.02,
    )
    bank_returns_after: Band = _v(
        (1.0, 1440, 7200),
        "minutes until a bank returns money of a payment that never succeeds",
        "RBI, 20 September 2019: within five days",
    )
    auto_refund_after: Band = _v(
        (1.0, 7200, 10080),
        "minutes until Razorpay's own refund of a second payment reaches the customer",
        f"{REFUNDS}: normal speed, 5 to 7 working days",
    )
    double_debit_asks_support: float = _v(
        0.30, "customers debited twice for a while who write to the shop", low=0.0, high=0.80
    )

    # ---- the purchase can end
    shop_cancels: float = _v(0.04, "purchases the shop cancels (sold out)", low=0.0, high=0.15)
    cancel_delay: Band = _v((1.0, 60, 2880), "minutes from the checkout to that end")
    shop_reports_end_after: float = _v(5, "minutes until the shop's own systems know it")
    valid_minutes: tuple[tuple[float, float], ...] = _v(
        ((0.15, 360), (0.85, 5760)), "share of purchases, and how long the offer is valid"
    )

    # ---- the person on duty
    person_hours: tuple[int, int] = _v((9, 21), "hours when a person answers (India time)")
    person_reacts: tuple[float, float] = _v(
        (5, 60), "minutes until a person looks at a new task", low=(1, 5), high=(60, 480)
    )
    person_refuses: float = _v(
        0.10, "requests refused although they were right", low=0.0, high=0.20
    )
    person_never_answers: float = _v(0.05, "requests nobody answers", low=0.0, high=0.20)
    approval_minutes: float = _v(2, "work for one approval")
    check_minutes: float = _v(5, "work for one unclear link or stuck case")
    double_payment_minutes: float = _v(10, "work to refund a payment by hand or to explain one")

    # ---- technical trouble
    webhook_delay: tuple[Band, ...] = _v(
        ((0.90, 0.02, 0.5), (0.08, 1, 30), (0.02, 60, 360)),
        "minutes until a webhook arrives",
        "Razorpay docs: repeated for 24 hours, order not promised. The shares are an assumption",
    )
    webhook_repeated: float = _v(0.10, "webhooks delivered twice")
    read_gets_no_answer: float = _v(
        0.02, "reads of an order without an answer: the state is unknown", low=0.0, high=0.20
    )
    create_answer_lost: float = _v(0.05, "new links whose confirmation never arrives")
    create_request_lost: float = _v(0.03, "link requests that never reach Razorpay")
    search_blind_minutes: float = _v(5, "minutes in which such a link cannot be found")
    message_fails: float = _v(0.02, "messages that cannot be sent")

    # ---- money
    payment_fee: float = _v(
        0.0236,
        "fee on every captured payment, also when it is refunded later",
        "Razorpay pricing: 2% plus 18% GST. No fee on an auto-refund (" + REFUNDS + ")",
    )
    message_cost_minor: int = _v(25, "one message, in paise")
    person_cost_minor_per_minute: int = _v(
        500, "a support person's time (Rs 300 an hour)", low=200, high=1500
    )
    complaint_cost_minor: int = _v(
        15_000, "extra cost of a complaint about money taken twice", low=0, high=100_000
    )
    complaint_delay: Band = _v((1.0, 1440, 4320), "minutes until that complaint")

    causes: Mapping[Cause, CauseProfile] = field(
        default_factory=lambda: dict(CAUSES),
        metadata={
            "meaning": "chances for each cause",
            "source": ASSUMPTION,
            "low": None,
            "high": None,
        },
    )

    def __post_init__(self) -> None:
        shares = {
            "outcomes": (self.pays_first_try, self.fails, self.abandons),
            "natural_mix": self.natural_mix,
            "causes": tuple(profile.share for profile in self.causes.values()),
            "available_hours": tuple(share for share, *_ in self.available_hours),
            "leaving_reasons": tuple(share for share, _ in self.leaving_reasons),
            "valid_minutes": tuple(share for share, _ in self.valid_minutes),
        }
        for name, parts in shares.items():
            if min(parts) < 0 or abs(sum(parts) - 1) > 1e-6:
                raise ValueError(f"The shares of '{name}' must add up to 1")
        if set(self.causes) != set(Cause):
            raise ValueError("Every cause needs a profile")
        for item in fields(self):
            value = getattr(self, item.name)
            if isinstance(value, (int, float)) and value < 0:
                raise ValueError(f"'{item.name}' cannot be negative")
            if isinstance(item.default, float) and item.name not in NOT_A_CHANCE and value > 1:
                raise ValueError(f"'{item.name}' is a chance and cannot be above 1")

    @property
    def sha256(self) -> str:
        return digest(asdict(self))


DEFAULTS: Final = CommercialAssumptions()


def _frozen(value: Any) -> Any:
    return tuple(_frozen(item) for item in value) if isinstance(value, list) else value


def changed(
    changes: Mapping[str, Any], base: CommercialAssumptions = DEFAULTS
) -> CommercialAssumptions:
    """New assumptions. A name that does not exist is an error, never ignored."""
    values = {name: _frozen(value) for name, value in changes.items() if name != "causes"}
    if unknown := set(values) - {item.name for item in fields(base)}:
        raise ValueError(f"Unknown assumptions: {sorted(unknown)}")
    if "causes" in changes:
        causes = dict(base.causes)
        for name, profile in changes["causes"].items():
            parts = {key: _frozen(value) for key, value in profile.items()}
            causes[Cause(name)] = replace(causes[Cause(name)], **parts)
        values["causes"] = causes
    return replace(base, **values)


def load(path: Path) -> CommercialAssumptions:
    return changed(json.loads(path.read_text(encoding="utf-8")))


def ranges() -> tuple[tuple[str, Any, Any], ...]:
    """Every value that is varied, with the low and the high end."""
    return tuple(
        (item.name, item.metadata["low"], item.metadata["high"])
        for item in fields(CommercialAssumptions)
        if item.metadata["low"] is not None
    )


def _shown(value: Any) -> str:
    if isinstance(value, tuple):
        return "(" + ", ".join(_shown(item) for item in value) + ")"
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)


def table(a: CommercialAssumptions = DEFAULTS) -> str:
    rows = ["| Name | Value | Varied | Meaning | Source |", "| --- | --- | --- | --- | --- |"]
    for item in fields(a):
        if item.name == "causes":
            continue
        low, high = item.metadata["low"], item.metadata["high"]
        varied = f"{_shown(low)} to {_shown(high)}" if low is not None else "no"
        rows.append(
            f"| `{item.name}` | {_shown(getattr(a, item.name))} | {varied} "
            f"| {item.metadata['meaning']} | {item.metadata['source']} |"
        )
    rows += [
        "",
        "| Cause (hidden) | Share of failures | Same method now | later | Gone | Other method "
        "| Succeeds late | Money left the account |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    rows += [
        f"| `{cause}` | {p.share:g} | {p.same_method:g} | {p.same_method_later:g} "
        f"| {_shown(p.clears)} | {p.other_method:g} | {p.late_success:g} | {p.money_left:g} |"
        for cause, p in a.causes.items()
    ]
    return "\n".join(rows)
