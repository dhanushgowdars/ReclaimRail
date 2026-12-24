"""Where a difference between two approaches comes from, purchase by purchase.

Everything is rebuilt from saved logs. The lines add up to the whole difference exactly:
a different sale goes to one cause, and each cost keeps its own column. The hidden facts
are used only here, after a run, to say why a customer was lost.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from app.domain.payments import FailureClass, FailurePolicy, VagueFailures
from app.simulation.purchases import PurchaseSet, SimulatedPurchase
from app.simulation.scoring import CaseScore, Log, score_cases

HIGH_AMOUNT_MINOR: Final = 1_000_000  # From Rs 10,000 a person must approve.


class LostBecause(StrEnum):
    """Why one approach missed a sale that the other approach made."""

    WAITED_FOR_BANK = "left while the uncertain-failure hold was running"
    WAITED_FOR_PERSON = "left while waiting for a person's approval"
    OWN_WAIT = "left before this approach's own fixed wait was over"
    LINK_TROUBLE = "no message, because the link was unclear or the message was refused"
    ANNOYED = "left after an extra message"
    NOT_ANSWERED = "got a message in time but did not pay from it"
    NO_PERMISSION = "may not be contacted"


@dataclass(frozen=True, slots=True)
class GapLine:
    """Our result minus theirs for one purchase, in paise."""

    seed: str
    purchase: int
    kind: str
    amount_minor: int
    # Who alone made the sale: "us", "them" or None when both or neither did.
    sold_by: str | None
    because: LostBecause | None
    sales_minor: int
    fees_minor: int
    messages_minor: int
    person_minor: int
    complaints_minor: int

    @property
    def high_amount(self) -> bool:
        return self.amount_minor >= HIGH_AMOUNT_MINOR

    @property
    def net_minor(self) -> int:
        return (
            self.sales_minor
            + self.fees_minor
            + self.messages_minor
            + self.person_minor
            + self.complaints_minor
        )


def failure_is_uncertain(
    purchase: SimulatedPurchase, vague: VagueFailures = VagueFailures.AS_BEFORE
) -> bool:
    """What the product can see, not what is hidden.

    The runs saved up to Stage 2.5c were played with the rule of that time, so their tables
    keep it.
    """
    checkout = purchase.checkout
    found = FailurePolicy(vague=vague).classify(
        error_code=checkout.error_code, error_reason=checkout.error_reason
    )
    return found is not FailureClass.DEFINITE


def by_purchase(log: Log) -> dict[int, list[Mapping[str, Any]]]:
    entries: dict[int, list[Mapping[str, Any]]] = defaultdict(list)
    for entry in log:
        if entry["purchase"] is not None:
            entries[entry["purchase"]].append(entry)
    return entries


def why_lost(
    purchase: SimulatedPurchase,
    entries: Sequence[Mapping[str, Any]],
    *,
    hold_minutes: float | None,
    vague: VagueFailures = VagueFailures.AS_BEFORE,
) -> LostBecause:
    """Why this approach did not sell. ``hold_minutes`` is None for the two rivals."""
    checkout = purchase.checkout
    if not checkout.contact_allowed:
        return LostBecause.NO_PERMISSION
    left_at = checkout.failed_at + purchase.hidden.gives_up_after
    messages = [entry["at"] for entry in entries if entry["what"] == "message_sent"]
    if messages and messages[0] < left_at:
        annoyed = any(entry["what"] == "customer_annoyed" for entry in entries)
        return LostBecause.ANNOYED if annoyed else LostBecause.NOT_ANSWERED
    if hold_minutes is None:
        return LostBecause.OWN_WAIT
    if failure_is_uncertain(purchase, vague) and left_at < checkout.failed_at + hold_minutes:
        return LostBecause.WAITED_FOR_BANK
    if any(entry.get("task") == "approval" for entry in entries):
        return LostBecause.WAITED_FOR_PERSON
    return LostBecause.LINK_TROUBLE


def gap_lines(
    purchases: PurchaseSet,
    ours: Log,
    theirs: Log,
    *,
    hold_minutes: float,
    vague: VagueFailures = VagueFailures.AS_BEFORE,
) -> tuple[GapLine, ...]:
    our_log, their_log = by_purchase(ours), by_purchase(theirs)
    lines = []
    for purchase, us, them in zip(
        purchases.purchases,
        score_cases(purchases, ours),
        score_cases(purchases, theirs),
        strict=True,
    ):
        number = purchase.checkout.number
        sold_by: str | None = None
        because: LostBecause | None = None
        if us.paid and not them.paid:
            sold_by = "us"
            because = why_lost(purchase, their_log[number], hold_minutes=None)
        elif them.paid and not us.paid:
            sold_by = "them"
            because = why_lost(purchase, our_log[number], hold_minutes=hold_minutes, vague=vague)
        lines.append(_line(purchases.seed, us, them, sold_by, because))
    return tuple(lines)


def _line(
    seed: str, us: CaseScore, them: CaseScore, sold_by: str | None, because: LostBecause | None
) -> GapLine:
    line = GapLine(
        seed=seed,
        purchase=us.purchase,
        kind=us.kind,
        amount_minor=us.amount_minor,
        sold_by=sold_by,
        because=because,
        sales_minor=us.kept_minor - them.kept_minor,
        fees_minor=them.fees_minor - us.fees_minor,
        messages_minor=them.message_cost_minor - us.message_cost_minor,
        person_minor=them.person_cost_minor - us.person_cost_minor,
        complaints_minor=them.complaint_cost_minor - us.complaint_cost_minor,
    )
    if line.net_minor != us.net_minor - them.net_minor:
        raise AssertionError(f"{seed} {us.purchase}: the parts do not add up")
    if line.sales_minor and sold_by is None:
        raise AssertionError(f"{seed} {us.purchase}: a sales difference without a cause")
    return line


def summarize(lines: Iterable[GapLine]) -> dict[str, Any]:
    lines = tuple(lines)
    causes: dict[str, dict[str, int]] = {}
    for line in lines:
        if line.sold_by is None or line.because is None:
            continue
        name = f"only {line.sold_by} sold; the other side: {line.because.value}"
        group = causes.setdefault(
            name, {"purchases": 0, "sales_minor": 0, "high_purchases": 0, "high_sales_minor": 0}
        )
        group["purchases"] += 1
        group["sales_minor"] += line.sales_minor
        if line.high_amount:
            group["high_purchases"] += 1
            group["high_sales_minor"] += line.sales_minor
    ranked = sorted(lines, key=lambda line: line.net_minor)
    return {
        "net_minor": sum(line.net_minor for line in lines),
        "sales_minor": sum(line.sales_minor for line in lines),
        "fees_minor": sum(line.fees_minor for line in lines),
        "messages_minor": sum(line.messages_minor for line in lines),
        "person_minor": sum(line.person_minor for line in lines),
        "complaints_minor": sum(line.complaints_minor for line in lines),
        "causes": dict(sorted(causes.items(), key=lambda item: item[1]["sales_minor"])),
        "net_by_kind_minor": {
            kind: sum(line.net_minor for line in lines if line.kind == kind)
            for kind in sorted({line.kind for line in lines})
        },
        "net_without_high_amounts_minor": sum(
            line.net_minor for line in lines if not line.high_amount
        ),
        "largest": [
            {
                "seed": line.seed,
                "purchase": line.purchase,
                "kind": line.kind,
                "amount_minor": line.amount_minor,
                "net_minor": line.net_minor,
                "because": line.because.value if line.because else None,
            }
            for line in (*ranked[:8], *reversed(ranked[-5:]))
        ],
    }


# ---- the person's work and the messages ------------------------------------------------


def person_tasks(
    purchases: PurchaseSet, log: Log, vague: VagueFailures = VagueFailures.AS_BEFORE
) -> list[dict[str, Any]]:
    """Every task of the person on duty, with what it led to."""
    entries = by_purchase(log)
    found = []
    for purchase in purchases.purchases:
        mine = entries[purchase.checkout.number]
        left_at = purchase.checkout.failed_at + purchase.hidden.gives_up_after
        paid_at = next((e["at"] for e in mine if e["what"] == "payment_succeeded"), None)
        for task in (entry for entry in mine if entry["what"] == "person_worked"):
            later = [entry for entry in mine if entry["at"] >= task["at"]]
            sold = next((e for e in later if e["what"] == "payment_succeeded"), None)
            if paid_at is not None and paid_at < task["at"]:
                result = "already paid"
            elif sold is not None:
                result = "sold through the link" if sold["via"] == "link" else "paid without us"
            else:
                result = "customer had left" if left_at <= task["at"] else "no sale"
            found.append(
                {
                    "seed": purchases.seed,
                    "purchase": purchase.checkout.number,
                    "task": task["task"],
                    "uncertain_failure": failure_is_uncertain(purchase, vague),
                    "reason": purchase.checkout.error_reason,
                    "high_amount": purchase.checkout.amount_minor >= HIGH_AMOUNT_MINOR,
                    "minutes_after_failure": round(task["at"] - purchase.checkout.failed_at),
                    "result": result,
                }
            )
    return found


def count_tasks(tasks: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    names = Counter(
        " | ".join(
            (
                str(task["task"]),
                "high amount" if task["high_amount"] else "ordinary amount",
                "uncertain failure" if task["uncertain_failure"] else "clear failure",
                str(task["result"]),
            )
        )
        for task in tasks
    )
    return dict(sorted(names.items()))
