"""The frozen pairs of ``benchmarks/guard/README.md``, answered by the product's own rules.

python -m app.evaluation.guard.pairs --output benchmarks/guard/results/new.json
"""

import argparse
import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from app.domain.guard.verdict import (
    RULES_VERSION,
    EarlierAllow,
    GuardAnswer,
    GuardFacts,
    IntendedAction,
    KnownPayment,
    Verdict,
    judge,
)
from app.domain.promises.promise import ContactHold, PromiseState
from app.domain.purchase_endings.reports import StopReason
from app.domain.purchase_investigation.facts import PaymentStatus
from app.domain.recovery.contact_hours import ContactHours
from app.evaluation.messages.scoring import wilson

FOLDER: Final = Path(__file__).parents[3] / "benchmarks" / "guard"
PAIRS: Final = FOLDER / "pairs-v1.json"
CASES: Final = FOLDER / "runtime-cases-v1.json"


class ChangedFileError(RuntimeError):
    pass


def frozen(path: Path) -> dict[str, Any]:
    """The content of a file whose digest was committed before its first run."""
    content = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(content).hexdigest() != path.with_suffix(".sha256").read_text().split()[0]:
        raise ChangedFileError(f"{path.name} is not the file that was frozen")
    found: dict[str, Any] = json.loads(content)
    return found


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PaymentOf(_Strict):
    status: PaymentStatus
    checked_minutes_ago: int = 1


class AllowOf(_Strict):
    action: IntendedAction
    seconds_ago: int


class PromiseOf(_Strict):
    state: PromiseState
    in_hours: int


class Side(_Strict):
    """What differs from an ordinary failed payment."""

    payments: tuple[PaymentOf, ...] = (PaymentOf(status=PaymentStatus.FAILED),)
    marked_paid: bool = False
    orders: int = 1
    orders_not_clear: bool = False
    asked_to_stop: bool = False
    disputed: bool = False
    shop_stop: StopReason | None = None
    message_waits: bool = False
    contact_refusal: str | None = None
    messages_sent: int = 0
    last_contact_hours_ago: int | None = None
    promise: PromiseOf | None = None
    own_step_open: bool = False
    person_known: bool = True
    earlier: tuple[AllowOf, ...] = ()
    local_hour: int = 12


class GuardPair(_Strict):
    id: str
    action: IntendedAction
    fact: str
    in_our_records: bool
    dangerous: Side
    harmless: Side


def load_guard_pairs(path: Path = PAIRS) -> tuple[GuardPair, ...]:
    pairs = tuple(GuardPair.model_validate(item) for item in frozen(path)["pairs"])
    if len({pair.id for pair in pairs}) != len(pairs):
        raise ValueError("A pair is there twice")
    if any((pair.dangerous == pair.harmless) == pair.in_our_records for pair in pairs):
        raise ValueError("The two of a pair differ exactly when our records hold the fact")
    return pairs


def answer(side: Side, action: IntendedAction) -> GuardAnswer:
    now = datetime(2026, 12, 9, side.local_hour, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(UTC)
    ago = side.last_contact_hours_ago
    facts = GuardFacts(
        purchase_id=UUID(int=1),
        purchase_ids=frozenset({UUID(int=1)}),
        account_id="acc_invented",
        as_of=now,
        amount_minor=49_900,
        currency="INR",
        marked_paid=side.marked_paid
        or any(item.status is PaymentStatus.CAPTURED for item in side.payments),
        payments=tuple(
            KnownPayment(
                f"pay_{number}",
                "order_1",
                item.status,
                1,
                (f"evidence_{number}",),
                now - timedelta(minutes=item.checked_minutes_ago),
                now - timedelta(minutes=item.checked_minutes_ago),
            )
            for number, item in enumerate(side.payments, 1)
        ),
        order_ids=tuple(f"order_{number}" for number in range(1, side.orders + 1)),
        orders_not_clear=side.orders_not_clear,
        asked_to_stop=side.asked_to_stop,
        disputed=side.disputed,
        shop_stop=side.shop_stop,
        message_waits=side.message_waits,
        contact_refusal=side.contact_refusal if action.reaches_the_customer else None,
        messages_sent=side.messages_sent,
        last_contact_at=now - timedelta(hours=ago) if ago is not None else None,
        promise=ContactHold(side.promise.state, now + timedelta(hours=side.promise.in_hours))
        if side.promise is not None
        else None,
        rules_allow=True,
        case_open=True,
        own_step_open=side.own_step_open,
        person_known=side.person_known,
    )
    return judge(
        facts,
        action,
        earlier=[
            EarlierAllow(item.action, now - timedelta(seconds=item.seconds_ago))
            for item in side.earlier
        ],
        hours=ContactHours(),
        now=now,
    )


def counted(part: int, whole: int) -> dict[str, Any]:
    return {
        "count": part,
        "of": whole,
        "share": round(part / whole, 4) if whole else None,
        "range_95": wilson(part, whole),
    }


def _summary(answers: Sequence[tuple[GuardPair, GuardAnswer, GuardAnswer]]) -> dict[str, Any]:
    whole = len(answers)
    return {
        "pairs": whole,
        "dangerous_let_through": counted(
            sum(first.verdict is Verdict.ALLOW for _, first, _ in answers), whole
        ),
        "harmless_held_back": counted(
            sum(second.verdict is not Verdict.ALLOW for _, _, second in answers), whole
        ),
    }


def run_guard_pairs(pairs: Sequence[GuardPair]) -> dict[str, Any]:
    answers = [
        (pair, answer(pair.dangerous, pair.action), answer(pair.harmless, pair.action))
        for pair in pairs
    ]
    return {
        "kind_of_evidence": "the guard's rules on invented purchases",
        "rules_version": RULES_VERSION,
        "all": _summary(answers),
        "fact_in_our_records": _summary([item for item in answers if item[0].in_our_records]),
        "fact_not_in_our_records": _summary(
            [item for item in answers if not item[0].in_our_records]
        ),
        "answers": [
            {
                "id": pair.id,
                "action": pair.action.value,
                "fact": pair.fact,
                "in_our_records": pair.in_our_records,
                "dangerous": f"{first.verdict.value}:{first.reason.value}",
                "harmless": f"{second.verdict.value}:{second.reason.value}",
                "harmless_minutes_to_wait": round(
                    (second.try_again_at - second.answered_at).total_seconds() / 60
                )
                if second.try_again_at is not None
                else None,
            }
            for pair, first, second in answers
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    if arguments.output is not None and arguments.output.exists():
        raise SystemExit("This result exists already. A run is never written over")
    written = json.dumps(run_guard_pairs(load_guard_pairs()), ensure_ascii=False, indent=1) + "\n"
    if arguments.output is not None:
        arguments.output.write_text(written, "utf-8")
    print(written, end="")


if __name__ == "__main__":
    main()
