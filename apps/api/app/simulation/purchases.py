"""Failed purchases with a visible part and a hidden part.

`Checkout` is what a real shop knows. `HiddenFacts` is what will happen, and only the
simulated world may read it. Approaches never receive a `SimulatedPurchase`.
"""

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from typing import Final

from app.simulation.assumptions import DEFAULT_ASSUMPTIONS, Assumptions
from app.simulation.luck import Luck

ARRIVAL_MINUTES: Final = 1440.0
METHODS: Final = (("upi", 0.70), ("card", 0.20), ("netbanking", 0.10))
# (share of purchases, from, to) in paise. Above Rs 10,000 a person must approve.
AMOUNTS: Final = (
    (0.45, 20_000, 99_900),
    (0.35, 100_000, 299_900),
    (0.14, 300_000, 999_900),
    (0.06, 1_000_000, 2_500_000),
)
CLEAR_ERRORS: Final = (
    ("BAD_REQUEST_ERROR", "payment_failed"),
    ("BAD_REQUEST_ERROR", "insufficient_funds"),
    ("BAD_REQUEST_ERROR", "incorrect_pin"),
    ("BAD_REQUEST_ERROR", "payment_declined"),
)
UNCERTAIN_ERRORS: Final = (
    ("GATEWAY_ERROR", "payment_timed_out"),
    ("BAD_REQUEST_ERROR", "payment_timed_out"),
    ("GATEWAY_ERROR", "bank_technical_error"),
    ("SERVER_ERROR", "server_error"),
)
OUTAGE_ERRORS: Final = (("GATEWAY_ERROR", "bank_not_available"),)


class FailureKind(StrEnum):
    CLEAR = "clear"
    UNCERTAIN = "uncertain"
    OUTAGE = "outage"


class Split(StrEnum):
    BUILD = "build"
    FINAL = "final"
    AFTER_AI = "after_ai"


# Chosen before any result existed. Only the build set may be opened today.
SPLIT_SEEDS: Final = {
    Split.BUILD: ("build-2026-12",),
    Split.FINAL: ("final-2026-12-a", "final-2026-12-b", "final-2026-12-c"),
    Split.AFTER_AI: ("after-ai-a", "after-ai-b", "after-ai-c"),
}
SPLIT_SIZES: Final = {Split.BUILD: 40, Split.FINAL: 120, Split.AFTER_AI: 120}
OPEN_SPLITS: Final = frozenset({Split.BUILD})


class SplitLockedError(PermissionError):
    pass


@dataclass(frozen=True, slots=True)
class Checkout:
    number: int
    order_id: str
    payment_id: str
    shop_number: str
    contact: str
    amount_minor: int
    method: str
    failed_at: float
    error_code: str
    error_reason: str
    contact_allowed: bool


@dataclass(frozen=True, slots=True)
class HiddenFacts:
    kind: FailureKind
    late_success_after: float | None
    own_retry_after: float | None
    own_retry_new_order: bool
    own_retry_succeeds: bool
    gives_up_after: float
    returned_after: float | None


@dataclass(frozen=True, slots=True)
class SimulatedPurchase:
    checkout: Checkout
    hidden: HiddenFacts


@dataclass(frozen=True, slots=True)
class Outage:
    method: str
    starts_at: float
    ends_at: float


@dataclass(frozen=True, slots=True)
class PurchaseSet:
    seed: str
    purchases: tuple[SimulatedPurchase, ...]
    outage: Outage


def _counts(total: int, shares: tuple[float, ...]) -> list[int]:
    """Split a total by share so that rare situations always appear."""
    exact = [total * share / sum(shares) for share in shares]
    counts = [int(value) for value in exact]
    by_remainder = sorted(range(len(shares)), key=lambda i: (counts[i] - exact[i], i))
    for index in by_remainder[: total - sum(counts)]:
        counts[index] += 1
    return counts


def _dealt(luck: Luck, name: str, total: int, shares: tuple[float, ...]) -> list[int]:
    """Give each purchase one option, in an order that depends only on the seed."""
    options = [i for i, count in enumerate(_counts(total, shares)) for _ in range(count)]
    order = sorted(range(total), key=lambda number: luck.number(name, number))
    dealt = [0] * total
    for option, number in zip(options, order, strict=True):
        dealt[number] = option
    return dealt


def _provider_id(prefix: str, seed: str, *name: object) -> str:
    text = "|".join((seed, *map(str, name)))
    return f"{prefix}_{sha256(text.encode()).hexdigest()[:20]}"


def build_purchases(
    seed: str,
    size: int,
    assumptions: Assumptions = DEFAULT_ASSUMPTIONS,
) -> PurchaseSet:
    """Build purchases from any seed. For the measured sets use `open_split`."""
    luck = Luck(seed)
    a = assumptions
    kinds = tuple(FailureKind)
    kind_of = _dealt(
        luck,
        "kind",
        size,
        (a.clear_failure_share, a.uncertain_failure_share, a.outage_failure_share),
    )
    amount_of = _dealt(luck, "amount band", size, tuple(share for share, *_ in AMOUNTS))
    method_of = _dealt(luck, "method", size, tuple(share for _, share in METHODS))

    outage_method = METHODS[0][0] if luck.happens(0.8, "outage method") else METHODS[2][0]
    outage_start = luck.between(0, ARRIVAL_MINUTES - a.outage_minutes[1], "outage start")
    outage = Outage(
        outage_method,
        outage_start,
        outage_start + luck.between(*a.outage_minutes, "outage length"),
    )

    purchases = []
    for number in range(size):
        kind = kinds[kind_of[number]]
        during_outage = kind is FailureKind.OUTAGE
        errors = {
            FailureKind.CLEAR: CLEAR_ERRORS,
            FailureKind.UNCERTAIN: UNCERTAIN_ERRORS,
            FailureKind.OUTAGE: OUTAGE_ERRORS,
        }[kind]
        code, reason = errors[int(luck.number(number, "error") * len(errors))]
        _, low, high = AMOUNTS[amount_of[number]]
        late_chance = {
            FailureKind.CLEAR: a.clear_late_success,
            FailureKind.UNCERTAIN: a.uncertain_late_success,
            FailureKind.OUTAGE: a.outage_late_success,
        }[kind]
        own_retry = (
            luck.minutes(a.own_retry_delay, number, "own retry delay")
            if luck.happens(a.pays_again_unasked, number, "own retry")
            else None
        )
        patience = luck.minutes(a.patience, number, "patience")
        purchases.append(
            SimulatedPurchase(
                checkout=Checkout(
                    number=number,
                    order_id=_provider_id("order", seed, number),
                    payment_id=_provider_id("pay", seed, number),
                    shop_number=f"SIM-{seed}-{number:03d}",
                    contact=f"+9100{int(luck.number(number, 'contact') * 1e4):04d}{number:04d}",
                    amount_minor=int(luck.between(low, high, number, "amount")) // 100 * 100,
                    method=outage.method if during_outage else METHODS[method_of[number]][0],
                    failed_at=(
                        luck.between(outage.starts_at, outage.ends_at, number, "failed at")
                        if during_outage
                        else luck.between(0, ARRIVAL_MINUTES, number, "failed at")
                    ),
                    error_code=code,
                    error_reason=reason,
                    contact_allowed=luck.happens(a.contact_allowed, number, "contact allowed"),
                ),
                hidden=HiddenFacts(
                    kind=kind,
                    late_success_after=(
                        luck.minutes(a.late_success_delay, number, "late delay")
                        if luck.happens(late_chance, number, "late success")
                        else None
                    ),
                    own_retry_after=own_retry,
                    own_retry_new_order=luck.happens(a.own_retry_new_order, number, "new order"),
                    own_retry_succeeds=luck.happens(a.own_retry_succeeds, number, "own success"),
                    # Someone who comes back still wants the purchase at that moment.
                    gives_up_after=max(patience, (own_retry or 0) + 5),
                    returned_after=(
                        luck.minutes((a.return_delay,), number, "return delay")
                        if luck.happens(a.returns_purchase, number, "returned")
                        else None
                    ),
                ),
            )
        )
    return PurchaseSet(seed=seed, purchases=tuple(purchases), outage=outage)


def open_split(split: Split) -> tuple[PurchaseSet, ...]:
    """The measured purchases. The final and after-AI sets stay closed."""
    if split not in OPEN_SPLITS:
        raise SplitLockedError(
            f"The '{split}' purchases are locked. The owner opens them after reviewing the "
            "frozen settings."
        )
    return tuple(build_purchases(seed, SPLIT_SIZES[split]) for seed in SPLIT_SEEDS[split])
