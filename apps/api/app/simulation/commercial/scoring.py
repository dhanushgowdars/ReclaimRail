"""Scores computed only from the log of a run. One line per checkout. Money is in paise.

`kept_minor` is the value of the sale, not the profit of the shop: the margin is unknown.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from statistics import mean, stdev
from typing import Any, Final

from app.simulation.commercial.assumptions import DEFAULTS, CommercialAssumptions
from app.simulation.commercial.purchases import CommercialSet, Outcome

Log = Sequence[Mapping[str, Any]]
# Two-sided 95% values of the t-table, by the number of sets.
T_VALUES: Final = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 8: 2.365, 10: 2.262}


@dataclass(frozen=True, slots=True)
class CaseScore:
    purchase: int
    outcome: str
    group: str
    amount_minor: int
    sales: int
    kept_minor: int
    fees_minor: int
    message_cost_minor: int
    person_cost_minor: int
    complaint_cost_minor: int
    net_minor: int
    # Customer harm
    messages: int
    messages_without_permission: int
    messages_after_payment_known: int
    messages_after_payment_readable: int
    messages_after_payment_unknown: int
    messages_after_end: int
    customers_annoyed: int
    duplicate_captures: int
    duplicate_captures_by_recovery: int
    temporary_double_debits: int
    temporary_double_debits_by_recovery: int
    minutes_debited_twice: float
    complaints: int
    paid_after_end: int
    # Human work
    person_tasks: int
    approvals_asked: int
    approvals_refused: int
    approvals_too_late: int
    approvals_without_answer: int
    person_minutes: float
    links: int


_LABELS: Final = frozenset({"purchase", "outcome", "group"})
SUMS: Final = tuple(item.name for item in fields(CaseScore) if item.name not in _LABELS)


def _score(number: int, outcome: str, group: str, amount: int, log: Log, a: Any) -> CaseScore:
    of: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for entry in log:
        of[entry["what"]].append(entry)
    captured, messages, work = of["payment_captured"], of["message_sent"], of["person_worked"]
    over = bool(of["paid_after_end"])
    sale = bool(captured) and not over and not of["will_be_returned"]
    kept = amount if sale else 0
    fees = sum(round(item["amount_minor"] * a.payment_fee) for item in captured)
    minutes = sum(item["minutes"] for item in work)
    message_cost = len(messages) * a.message_cost_minor
    person_cost = round(minutes * a.person_cost_minor_per_minute)
    complaint_cost = len(of["customer_complained"]) * a.complaint_cost_minor
    # Each double debit starts and ends once, so the two lists belong together.
    pairs = list(zip(of["debited_twice"], of["debited_once_again"], strict=True))
    temporary = [(start, end) for start, end in pairs if not end["was_captured_twice"]]
    approvals = [item for item in work if item["task"] == "approval"]
    asked = sum(item["task"] == "approval" for item in of["person_asked"])
    paid_already = Counter(item["payment_was"] for item in messages)
    return CaseScore(
        purchase=number,
        outcome=outcome,
        group=group,
        amount_minor=amount,
        sales=int(sale),
        kept_minor=kept,
        fees_minor=fees,
        message_cost_minor=message_cost,
        person_cost_minor=person_cost,
        complaint_cost_minor=complaint_cost,
        net_minor=kept - fees - message_cost - person_cost - complaint_cost,
        messages=len(messages),
        messages_without_permission=sum(not item["allowed"] for item in messages),
        messages_after_payment_known=paid_already["known"],
        messages_after_payment_readable=paid_already["readable"],
        messages_after_payment_unknown=paid_already["unknown"],
        messages_after_end=sum(bool(item["purchase_over"]) for item in messages),
        customers_annoyed=int(bool(of["customer_annoyed"])),
        duplicate_captures=len(of["duplicate_capture"]),
        duplicate_captures_by_recovery=sum(
            item["caused_by"] == "recovery" for item in of["duplicate_capture"]
        ),
        temporary_double_debits=len(temporary),
        temporary_double_debits_by_recovery=sum(
            start["caused_by"] == "recovery" for start, _ in temporary
        ),
        minutes_debited_twice=round(sum(end["minutes"] for _, end in pairs), 2),
        complaints=len(of["customer_complained"]),
        paid_after_end=len(of["paid_after_end"]),
        person_tasks=len(work),
        approvals_asked=asked,
        approvals_refused=sum(item["answer"] == "no" for item in approvals),
        approvals_too_late=sum(bool(item["customer_left"]) for item in approvals),
        approvals_without_answer=asked - len(approvals),
        person_minutes=minutes,
        links=len(of["link_created"]),
    )


def score_cases(
    purchases: CommercialSet, log: Log, a: CommercialAssumptions = DEFAULTS
) -> tuple[CaseScore, ...]:
    per_purchase: dict[int, list[Mapping[str, Any]]] = defaultdict(list)
    for entry in log:
        if entry["purchase"] is not None:
            per_purchase[entry["purchase"]].append(entry)
    return tuple(
        _score(
            item.visible.number,
            item.hidden.outcome.value,
            item.group,
            item.visible.amount_minor,
            per_purchase[item.visible.number],
            a,
        )
        for item in purchases.purchases
    )


def total(cases: Iterable[CaseScore]) -> dict[str, float]:
    cases = tuple(cases)
    return {"checkouts": len(cases)} | {
        name: round(sum(getattr(case, name) for case in cases), 2) for name in SUMS
    }


def paired_range(differences: Sequence[float]) -> dict[str, float] | None:
    """The 95% range of the average per set. None when the number of sets has no table value."""
    if len(differences) not in T_VALUES:
        return None
    middle = mean(differences)
    half = T_VALUES[len(differences)] * stdev(differences) / len(differences) ** 0.5
    return {
        "average_per_set": round(middle),
        "low": round(middle - half),
        "high": round(middle + half),
    }


def _natural(a: CommercialAssumptions, outcome: str) -> float:
    """How much one checkout of the study counts in a shop with the natural mix."""
    study = (a.pays_first_try, a.fails, a.abandons)
    place = [str(item) for item in Outcome].index(outcome)
    return a.natural_mix[place] / study[place] if study[place] else 0.0


def compare(
    sets: Sequence[Sequence[CaseScore]],
    nothing: Sequence[Sequence[CaseScore]],
    a: CommercialAssumptions = DEFAULTS,
) -> dict[str, Any]:
    """Against no outreach, on the same checkouts, set by set."""
    pairs = [
        pair
        for ours, theirs in zip(sets, nothing, strict=True)
        for pair in zip(ours, theirs, strict=True)
    ]
    if any(ours.purchase != theirs.purchase for ours, theirs in pairs):
        raise ValueError("Only the same checkouts can be compared")

    def by_group(value: Callable[[CaseScore], float]) -> dict[str, float]:
        sums: dict[str, float] = defaultdict(float)
        for ours, theirs in pairs:
            sums[ours.group] += value(ours) - value(theirs)
        return {name: round(sums[name], 2) for name in sorted(sums)}

    cases = [ours for ours, _ in pairs]
    net = [
        sum(case.net_minor for case in ours) - sum(case.net_minor for case in theirs)
        for ours, theirs in zip(sets, nothing, strict=True)
    ]
    weighted = sum((o.net_minor - t.net_minor) * _natural(a, o.outcome) for o, t in pairs)
    return {
        "totals": total(cases),
        "extra_sales": sum(o.sales - t.sales for o, t in pairs),
        "sales_won": sum(o.sales > t.sales for o, t in pairs),
        # Customers who would have bought without us and did not.
        "sales_lost": sum(o.sales < t.sales for o, t in pairs),
        "extra_revenue_minor": sum(o.kept_minor - t.kept_minor for o, t in pairs),
        "extra_net_minor": sum(net),
        "extra_net_per_set_minor": net,
        "extra_net_range_minor": paired_range(net),
        "extra_net_natural_mix_per_100_minor": round(100 * weighted / len(pairs)),
        "extra_sales_by_group": by_group(lambda case: case.sales),
        "extra_net_by_group_minor": by_group(lambda case: case.net_minor),
    }


def as_dicts(cases: Iterable[CaseScore]) -> list[dict[str, Any]]:
    return [asdict(case) for case in cases]
