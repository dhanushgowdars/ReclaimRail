"""A shop ends a purchase: once, in any order, and for good (AR-10, T-18, T-27)."""

import asyncio
import json
from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import permutations
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.domain.payments import PaymentState
from app.domain.purchase_endings.late_payments import (
    LatePaymentReason,
    PaymentSeen,
    why_a_person_looks,
)
from app.domain.purchase_endings.reports import (
    MOST_REPORTS,
    NOTHING_REPORTED,
    PurchaseReport,
    Standing,
    StopReason,
    can_change_again,
    standing,
    why_not_to_ask,
)
from app.services.order_registration_service import OrderToRegister
from app.services.purchase_ending_service import (
    HTTP_STATUS,
    NotAReportError,
    PurchaseKey,
    PurchaseReportsInMemory,
    ReportDisposition,
    ReportReceipt,
    load_standing,
    read_report,
    take_report,
)

NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)
SHOP, NUMBER, AMOUNT = "acc_shop", "A-1001", 49_900
KEY = PurchaseKey(SHOP, NUMBER)


def body(sequence: int, status: str, amount: int | None = None, **changes: Any) -> dict[str, Any]:
    money = {} if amount is None else {"amount_minor": amount, "currency": "INR"}
    return {
        "version": 1,
        "event_id": str(UUID(int=sequence)),
        "purchase_number": NUMBER,
        "sequence": sequence,
        "status": status,
        "occurred_at": NOW.isoformat(),
        **money,
        **changes,
    }


def report(sequence: int, status: str, amount: int | None = None, **changes: Any) -> PurchaseReport:
    return read_report(json.dumps(body(sequence, status, amount, **changes)).encode())


async def tell(
    store: PurchaseReportsInMemory, reports: Iterable[PurchaseReport], shop: str = SHOP
) -> list[ReportReceipt]:
    return [
        await take_report(store, account_id=shop, report=item, received_at=NOW) for item in reports
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["cancelled", "expired"])
async def test_an_end_stops_every_amount_and_repeats_change_nothing(status: str) -> None:
    store = PurchaseReportsInMemory()
    receipts = await tell(store, [report(1, status)] * 5)
    assert [item.disposition for item in receipts] == [
        ReportDisposition.ACCEPTED,
        *[ReportDisposition.ALREADY_KNOWN] * 4,
    ]
    assert len(await store.reports(KEY)) == 1
    found = await load_standing(store, KEY)
    reason = why_not_to_ask(found, amount_minor=AMOUNT, currency="INR")
    assert reason is StopReason(status) and not can_change_again(reason)


@pytest.mark.asyncio
async def test_the_order_of_arrival_makes_no_difference() -> None:
    said = [
        report(1, "amount_changed", 60_000),
        report(2, "amount_changed", 70_000),
        report(3, "cancelled"),
        report(4, "expired"),
        report(5, "amount_changed", 80_000),
    ]
    found = set()
    for order in permutations(said):
        store = PurchaseReportsInMemory()
        # Everything comes a second time as well, in the opposite order.
        await tell(store, [*order, *reversed(order)])
        assert len(await store.reports(KEY)) == 5
        found.add(await load_standing(store, KEY))
    assert found == {Standing(StopReason.CANCELLED, 80_000, "INR")}


def test_a_changed_amount_stops_only_the_old_amount() -> None:
    late_first = standing([report(2, "amount_changed", 54_900), report(1, "amount_changed", 1)])
    assert why_not_to_ask(late_first, amount_minor=54_900, currency="INR") is None
    for amount, currency in ((AMOUNT, "INR"), (54_900, "USD"), (1, "INR")):
        reason = why_not_to_ask(late_first, amount_minor=amount, currency=currency)
        assert reason is StopReason.AMOUNT_CHANGED and can_change_again(reason)
    back = standing([report(1, "amount_changed", 1), report(2, "amount_changed", AMOUNT)])
    assert why_not_to_ask(back, amount_minor=AMOUNT, currency="INR") is None
    assert why_not_to_ask(NOTHING_REPORTED, amount_minor=AMOUNT, currency="INR") is None


@pytest.mark.asyncio
async def test_two_amounts_with_one_number_stop_everything_until_a_newer_one() -> None:
    store = PurchaseReportsInMemory()
    other = report(1, "amount_changed", 70_000, event_id=str(uuid4()))
    receipts = await tell(store, [report(1, "amount_changed", 60_000), other, other])
    assert [item.disposition for item in receipts] == [
        ReportDisposition.ACCEPTED,
        ReportDisposition.CONFLICT,
        ReportDisposition.ALREADY_KNOWN,
    ]
    for amount in (AMOUNT, 60_000, 70_000):
        found = await load_standing(store, KEY)
        assert why_not_to_ask(found, amount_minor=amount, currency="INR") is (
            StopReason.AMOUNT_UNCLEAR
        )
    await tell(store, [report(2, "amount_changed", 60_000)])
    found = await load_standing(store, KEY)
    assert why_not_to_ask(found, amount_minor=60_000, currency="INR") is None


@pytest.mark.asyncio
async def test_a_used_event_with_another_word_still_ends_the_purchase() -> None:
    """A mistake of the shop must not swallow its cancellation."""
    store = PurchaseReportsInMemory()
    first, second = report(1, "amount_changed", AMOUNT), report(1, "cancelled")
    assert first.event_id == second.event_id
    receipts = await tell(store, [first, second])
    assert receipts[1].disposition is ReportDisposition.CONFLICT and receipts[1].confirms
    assert receipts[1].standing.ended is StopReason.CANCELLED
    assert [item.contradicts for item in await store.reports(KEY)] == [False, True]


@pytest.mark.asyncio
async def test_many_reports_at_once_keep_each_one_once() -> None:
    store = PurchaseReportsInMemory()
    said = [report(1, "cancelled"), report(2, "expired")] * 5
    receipts = await asyncio.gather(
        *(take_report(store, account_id=SHOP, report=item, received_at=NOW) for item in said)
    )
    new = [item for item in receipts if item.disposition is ReportDisposition.ACCEPTED]
    assert len(new) == 2 == len(await store.reports(KEY))


@pytest.mark.asyncio
async def test_a_flood_of_amounts_is_not_kept_and_an_end_always_is() -> None:
    store = PurchaseReportsInMemory()
    await tell(store, [report(n, "amount_changed", AMOUNT) for n in range(1, MOST_REPORTS + 1)])
    (refused,) = await tell(store, [report(99, "amount_changed", AMOUNT)])
    assert refused.disposition is ReportDisposition.TOO_MANY and not refused.confirms
    found = await load_standing(store, KEY)
    assert why_not_to_ask(found, amount_minor=AMOUNT, currency="INR") is StopReason.AMOUNT_UNCLEAR
    (ended, again, more) = await tell(
        store, [report(100, "cancelled"), report(100, "cancelled"), report(101, "expired")]
    )
    assert ended.standing.ended is StopReason.CANCELLED
    assert again.disposition is ReportDisposition.ALREADY_KNOWN
    assert more.disposition is ReportDisposition.TOO_MANY
    assert len(await store.reports(KEY)) == MOST_REPORTS + 1


@pytest.mark.asyncio
async def test_a_report_ends_only_the_purchase_of_the_shop_that_signed_it() -> None:
    store = PurchaseReportsInMemory()
    await tell(store, [report(1, "cancelled")], shop="acc_other")
    assert await load_standing(store, KEY) == NOTHING_REPORTED


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "paid"},
        {"status": "reopened"},
        {"version": 2},
        {"sequence": 0},
        {"sequence": "1"},
        {"sequence": True},
        {"event_id": "1"},
        {"purchase_number": "  "},
        {"purchase_number": "A\u0000"},
        {"purchase_number": "x" * 129},
        {"occurred_at": "2026-12-28T10:00:00"},
        {"amount_minor": 1, "currency": "INR"},
        {"status": "amount_changed"},
        {"status": "amount_changed", "amount_minor": 1},
        {"status": "amount_changed", "amount_minor": 0, "currency": "INR"},
        {"status": "amount_changed", "amount_minor": 1.5, "currency": "INR"},
        {"reason": "the customer +919999999999 called"},
        {"account_id": "acc_other"},
    ],
)
def test_nothing_else_is_a_report_and_no_error_repeats_it(changes: dict[str, Any]) -> None:
    with pytest.raises(NotAReportError) as problem:
        read_report(json.dumps(body(1, "cancelled") | changes).encode())
    text = str(problem.value)
    assert "9999" not in text and "acc_other" not in text and problem.value.__cause__ is None
    with pytest.raises(NotAReportError):
        read_report(b"\xff not json")
    with pytest.raises(NotAReportError) as unknown:
        read_report(json.dumps(body(1, "cancelled") | {"+919999999999": 1}).encode())
    assert "9999" not in str(unknown.value)


@pytest.mark.parametrize("number", ["A-1", "  A  1 ", "नमस्ते", "a\tb"])
def test_the_number_has_the_same_form_as_in_a_reported_order(number: str) -> None:
    order = OrderToRegister(
        order_id="order_1", purchase_number=number, amount_minor=1, currency="inr"
    )
    changed = report(1, "amount_changed", purchase_number=number, amount_minor=1, currency="inr")
    assert (changed.purchase_number, changed.currency) == (order.purchase_number, order.currency)


def test_a_report_cannot_be_changed_afterwards() -> None:
    with pytest.raises(ValidationError):
        report(1, "cancelled").sequence = 2  # type: ignore[misc]


@pytest.mark.parametrize(
    ("status", "amount", "expected"),
    [
        ("cancelled", None, LatePaymentReason.PAID_AND_CANCELLED),
        ("expired", None, LatePaymentReason.PAID_AND_EXPIRED),
        ("amount_changed", 54_900, LatePaymentReason.PAID_ANOTHER_AMOUNT),
        ("amount_changed", AMOUNT, None),
    ],
)
def test_money_for_an_ended_purchase_goes_to_a_person(
    status: str, amount: int | None, expected: LatePaymentReason | None
) -> None:
    found = standing([report(1, status, amount)])

    def look(state: PaymentState, refunded: int = 0) -> LatePaymentReason | None:
        return why_a_person_looks(PaymentSeen("pay_1", state, AMOUNT, refunded, "INR"), found)

    assert look(PaymentState.CAPTURED) is look(PaymentState.AUTHORIZED) is expected
    assert look(PaymentState.CAPTURED, 100) is expected, "a part is still there"
    assert look(PaymentState.CAPTURED, AMOUNT) is None
    for state in (PaymentState.FAILED, PaymentState.REFUNDED, PaymentState.CREATED):
        assert look(state) is None


def test_the_answers_of_the_entry_are_the_ones_the_shop_understands() -> None:
    assert set(HTTP_STATUS) == set(ReportDisposition)
    confirming = {
        HTTP_STATUS[i] for i in ReportDisposition if ReportReceipt(i, Standing()).confirms
    }
    assert confirming == {200, 202, 409}
