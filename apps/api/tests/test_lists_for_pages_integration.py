"""Lists and totals that pages need: receipts, customer messages, cases and the ledger.

Over HTTP and against PostgreSQL. Razorpay is a stand-in, so an answer "provider_events" here is
only what the product says about stored events. Every test has two shops.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
import pytest_asyncio
from sqlalchemy import delete, event, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import close_database, get_database_session
from app.db.models.customer_message import CustomerMessage
from app.db.models.order_registration import OrderRegistration
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction
from app.db.models.recovery_receipt import RecoveryReceipt
from app.db.models.webhook import WebhookEvent
from app.main import app
from app.services.customer_message_service import list_customer_messages
from app.services.recovery_dashboard_service import Period, load_recovery_dashboard_summary
from app.services.recovery_outcome_batch import settle_recovery_refunds
from app.services.recovery_receipt_service import issue_case_receipt, issue_purchase_receipt
from tests.test_customer_message_integration import resolve, say
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_safe_core_integration import (
    learn_shop_number,
    root_of,
    second_order,
    settle,
    shop_number,
)

__all__ = ["shop"]
pytestmark = pytest.mark.asyncio

REVIEWER = {"X-ReclaimRail-Reviewer-Token": "reviewer-secret"}
RECEIPTS = "/recovery/dashboard/receipts"
MESSAGES = "/recovery/customer-messages"
CASES = "/recovery/dashboard/cases"
SUMMARY = "/recovery/dashboard/summary"
LEDGER = "/recovery/dashboard/ledger"
OUTCOMES = "/recovery/dashboard/outcomes"
NOT_FOR_A_PERIOD = {
    "revenue_at_risk_minor",
    "active_case_count",
    "possible_double_payment_minor",
    "possible_double_payment_count",
    "pending_outcome_count",
    "active_incident_revenue_at_risk_minor",
    "open_incident_count",
}


@pytest_asyncio.fixture(autouse=True)
async def _only_our_receipts(shop: Shop) -> AsyncIterator[None]:  # noqa: F811
    yield
    async with shop.sessions.begin() as session:
        await session.execute(
            delete(RecoveryReceipt).where(
                or_(
                    RecoveryReceipt.account_id.like("acc_purchase_%"),
                    RecoveryReceipt.account_id.is_(None),
                )
            )
        )


@pytest_asyncio.fixture
async def other(shop: Shop) -> AsyncIterator[Shop]:  # noqa: F811
    suffix = uuid4().hex
    another = Shop(shop.sessions, f"acc_purchase_{suffix}", f"order_{suffix}")
    yield another
    await another.cleanup()


@pytest_asyncio.fixture
async def client(shop: Shop) -> AsyncIterator[httpx2.AsyncClient]:  # noqa: F811
    async def session() -> AsyncIterator[AsyncSession]:
        async with shop.sessions() as database_session:
            yield database_session

    app.dependency_overrides[get_database_session] = session
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
    app.dependency_overrides.clear()
    get_settings.cache_clear()
    await close_database()


async def ask(client: httpx2.AsyncClient, path: str, **params: Any) -> dict[str, Any]:
    response = await client.get(path, params=params, headers=REVIEWER)
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


async def failed_case(shop: Shop, number: str | None = None, name: str = "a") -> UUID:  # noqa: F811
    """A failed payment on an order of its own, with a case."""
    order_id = shop.order_id if name == "a" else f"order_{name}{shop.order_id[-20:]}"
    notes = {} if number is None else {"notes": {"purchase_id": number}}
    await shop.webhook(name, "failed", 0, order_id=order_id, extra=notes)
    opened = await shop.open_case(name, 1)
    assert opened.recovery_case is not None
    return opened.recovery_case.id


async def recovered(shop: Shop, minute: float = 5) -> UUID:  # noqa: F811
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    assert await shop.reconcile(case_id, action_id, minute) == "recovered"
    return case_id


async def refund(shop: Shop, amount: int, minute: float) -> None:  # noqa: F811
    await shop.webhook(
        "link",
        "captured",
        minute,
        order_id=f"order_link_{shop.order_id[-20:]}",
        extra={"amount_refunded": amount},
    )
    await settle_recovery_refunds(shop.sessions, reference_time=at(minute), batch_size=100)


async def receipt(shop: Shop, case_id: UUID, minute: float) -> RecoveryReceipt:  # noqa: F811
    async with shop.sessions.begin() as session:
        issued = await issue_case_receipt(session, recovery_case_id=case_id, issued_at=at(minute))
        assert issued is not None
        return issued


async def mark_events(shop: Shop, name: str, source: object) -> None:  # noqa: F811
    """The events of one payment get a mark of where they come from."""
    async with shop.sessions.begin() as session:
        for stored in await session.scalars(
            select(WebhookEvent)
            .join(
                PaymentStateTransition, PaymentStateTransition.webhook_event_id == WebhookEvent.id
            )
            .join(PaymentAttempt, PaymentAttempt.id == PaymentStateTransition.payment_attempt_id)
            .where(PaymentAttempt.provider_payment_id == shop.payment_id(name))
        ):
            stored.payload = stored.payload | {"reclaimrail_evidence_source": source}


# --- Who may ask, and what is not a question. ---------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [f"{RECEIPTS}?account_id=a", MESSAGES, CASES, SUMMARY, f"{LEDGER}?entry=recovered", OUTCOMES],
)
async def test_nobody_reads_without_the_token_of_a_reviewer(
    client: httpx2.AsyncClient, path: str
) -> None:
    assert (await client.get(path)).status_code == 401
    wrong = {"X-ReclaimRail-Reviewer-Token": "wrong"}
    assert (await client.get(path, headers=wrong)).status_code == 401


NAIVE, AWARE, EARLIER = "2026-08-26T15:00:00", "2026-08-26T15:00:00Z", "2026-08-26T14:59:59Z"


@pytest.mark.parametrize(
    ("path", "params"),
    [
        # A list of receipts always belongs to somebody.
        (RECEIPTS, {}),
        (RECEIPTS, {"limit": 5}),
        (RECEIPTS, {"account_id": ""}),
        (RECEIPTS, {"account_id": "a\x00"}),
        (RECEIPTS, {"account_id": "a", "limit": 101}),
        (RECEIPTS, {"account_id": "a", "limit": 0}),
        (RECEIPTS, {"account_id": "a", "offset": -1}),
        (RECEIPTS, {"account_id": "a", "offset": 10_001}),
        (MESSAGES, {"offset": -1}),
        (MESSAGES, {"offset": 10_001}),
        (MESSAGES, {"limit": 101}),
        (MESSAGES, {"order": "loudest_first"}),
        (MESSAGES, {"account_id": "a\x00"}),
        (CASES, {"order_number": ""}),
        (CASES, {"order_number": "   "}),
        (CASES, {"order_number": "a\x00"}),
        (CASES, {"order_number": "a" * 129}),
        (CASES, {"account_id": "a" * 129}),
        (SUMMARY, {"since": NAIVE}),
        (SUMMARY, {"until": "yesterday"}),
        (SUMMARY, {"since": AWARE, "until": AWARE}),
        (SUMMARY, {"since": AWARE, "until": EARLIER}),
        (SUMMARY, {"since": "0001-01-01T00:00:00+05:30"}),
        # A bare number names no time zone, whatever it counts.
        (SUMMARY, {"since": "1756220400"}),
        (SUMMARY, {"until": "1756220400.5"}),
        (LEDGER, {"entry": "recovered", "since": "1756220400000"}),
        (LEDGER, {"entry": "recovered", "since": NAIVE}),
        (LEDGER, {"entry": "recovered", "since": AWARE, "until": EARLIER}),
        # An empty list would say that nothing was at risk.
        (LEDGER, {"entry": "at_risk", "since": AWARE}),
        (LEDGER, {"entry": "possible_double_payment", "until": AWARE}),
    ],
)
async def test_a_bad_question_is_refused(
    client: httpx2.AsyncClient, path: str, params: dict[str, Any]
) -> None:
    response = await client.get(path, params=params, headers=REVIEWER)
    assert response.status_code == 422, response.text


# --- Receipts of one shop. ----------------------------------------------------------------------


async def test_a_shop_has_the_newest_version_of_each_of_its_receipts(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    other: Shop,
) -> None:
    first = await failed_case(shop, "ORD-1")
    second = await failed_case(shop, None, "b")
    foreign = await failed_case(other, "ORD-1")
    await receipt(shop, first, 2)
    await receipt(shop, second, 3)
    await receipt(other, foreign, 4)
    await shop.replan(first, 5)
    newest = await receipt(shop, first, 6)

    listed = await ask(client, RECEIPTS, account_id=shop.account_id)

    assert [item["recovery_case_id"] for item in listed["receipts"]] == [str(first), str(second)]
    assert (listed["total_count"], listed["status"], listed["reason"]) == (2, None, None)
    top, below = listed["receipts"]
    assert (top["id"], top["receipt_number"], top["superseded_at"]) == (str(newest.id), 2, None)
    assert (top["amount_minor"], top["currency"], top["order_number"]) == (AMOUNT, "INR", "ORD-1")
    assert (top["account_id"], top["evidence_kind"]) == (shop.account_id, "provider_events")
    assert below["order_number"] is None
    assert "document" not in top

    # The other shop has the same number and its own receipt. A shop without any has none.
    (theirs,) = (await ask(client, RECEIPTS, account_id=other.account_id))["receipts"]
    assert (theirs["recovery_case_id"], theirs["order_number"]) == (str(foreign), "ORD-1")
    nobody = await ask(client, RECEIPTS, account_id="acc_nobody")
    assert (nobody["receipts"], nobody["total_count"]) == ([], 0)
    assert (nobody["status"], nobody["reason"]) == (
        "incomplete_or_unavailable",
        "no_receipt_was_issued",
    )

    # As before, one case shows every version. Together with a shop it shows only that shop's.
    versions = await ask(client, RECEIPTS, recovery_case_id=str(first))
    assert [item["receipt_number"] for item in versions["receipts"]] == [2, 1]
    assert versions["total_count"] == 2
    crossed = await ask(client, RECEIPTS, recovery_case_id=str(first), account_id=other.account_id)
    assert (crossed["receipts"], crossed["total_count"]) == ([], 0)


async def test_pages_of_receipts_hold_each_one_once(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    other: Shop,
) -> None:
    # All written in the same moment, so only the ID can order them.
    for name in ("a", "b", "c", "d", "e"):
        await receipt(shop, await failed_case(shop, None, name), 2)
    await receipt(other, await failed_case(other), 2)

    pages = [
        await ask(client, RECEIPTS, account_id=shop.account_id, limit=2, offset=offset)
        for offset in (0, 2, 4, 6)
    ]

    assert [len(page["receipts"]) for page in pages] == [2, 2, 1, 0]
    assert {page["total_count"] for page in pages} == {5}
    # A page behind the last one is empty. It does not say that there is no receipt.
    assert pages[-1]["status"] is None
    seen = [item["id"] for page in pages for item in page["receipts"]]
    assert len(set(seen)) == 5
    whole = await ask(client, RECEIPTS, account_id=shop.account_id)
    assert [item["id"] for item in whole["receipts"]] == seen


async def test_a_receipt_with_records_of_another_shop_shows_nothing_of_them(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
) -> None:
    case_id = await failed_case(shop, "ORD-1")
    async with shop.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == shop.payment_id("a"))
            .values(account_id="acc_somebody_else")
        )
    await receipt(shop, case_id, 2)

    assert (await ask(client, RECEIPTS, account_id=shop.account_id))["total_count"] == 0
    assert (await ask(client, RECEIPTS, account_id="acc_somebody_else"))["total_count"] == 0
    (item,) = (await ask(client, RECEIPTS, recovery_case_id=str(case_id)))["receipts"]
    assert [item[name] for name in ("account_id", "amount_minor", "currency", "order_number")] == [
        None
    ] * 4
    assert item["evidence_kind"] == "unknown"


# --- Customer messages. -------------------------------------------------------------------------


async def test_messages_have_a_total_and_pages(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    other: Shop,
) -> None:
    await failed_case(shop)
    await failed_case(other)
    # Two of them came in the same moment.
    mine = [
        (await say(shop, "I have already paid", minute)).message_id for minute in (3, 4, 4, 5, 6)
    ]
    await say(other, "I have already paid", 3)
    asked = {"account_id": shop.account_id}

    default = await ask(client, MESSAGES, **asked)
    in_order = [item["message_id"] for item in default["messages"]]
    assert set(in_order) == {str(item) for item in mine}
    assert (in_order[0], in_order[-1]) == (str(mine[0]), str(mine[-1]))
    assert (default["total_count"], default["limit"], default["offset"]) == (5, 50, 0)

    pages = [await ask(client, MESSAGES, **asked, limit=2, offset=offset) for offset in (0, 2, 4)]
    assert [item["message_id"] for page in pages for item in page["messages"]] == in_order
    assert {page["total_count"] for page in pages} == {5}
    newest = await ask(client, MESSAGES, **asked, order="newest_first")
    assert [item["message_id"] for item in newest["messages"]] == in_order[::-1]
    oldest = await ask(client, MESSAGES, **asked, order="oldest_first")
    assert [item["message_id"] for item in oldest["messages"]] == in_order

    # One is new and one is read while somebody turns the pages.
    late = (await say(shop, "I have already paid", 7)).message_id
    await resolve(shop, mine[0], 8)
    after = await ask(client, MESSAGES, **asked, limit=2, offset=4)
    assert (after["total_count"], [item["message_id"] for item in after["messages"]]) == (
        5,
        [str(late)],
    )
    assert (await ask(client, MESSAGES, **asked, open_only=False))["total_count"] == 6
    one = await ask(client, MESSAGES, message_id=str(mine[0]))
    assert (one["total_count"], one["messages"][0]["message_id"]) == (1, str(mine[0]))
    crossed = await ask(client, MESSAGES, message_id=str(mine[0]), account_id=other.account_id)
    assert (crossed["total_count"], crossed["messages"]) == (0, [])
    no_case = await ask(client, MESSAGES, recovery_case_id=str(uuid4()))
    assert (no_case["total_count"], no_case["messages"]) == (0, [])


async def test_messages_that_moved_up_come_first_only_in_the_order_of_today(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
) -> None:
    await failed_case(shop)
    first, second = [
        (await say(shop, "I have already paid", minute)).message_id for minute in (3, 4)
    ]
    async with shop.sessions.begin() as session:
        await session.execute(
            update(CustomerMessage)
            .where(CustomerMessage.id == second)
            .values(pause_state="escalated", pause_due_at=at(5), pause_escalated_at=at(6))
        )
    asked = {"account_id": shop.account_id}

    async def order_of(**params: str) -> list[str]:
        return [
            item["message_id"]
            for item in (await ask(client, MESSAGES, **asked, **params))["messages"]
        ]

    assert await order_of() == [str(second), str(first)]
    assert await order_of(order="oldest_first") == [str(first), str(second)]
    moved = await ask(client, MESSAGES, **asked, escalated_only=True)
    assert (moved["total_count"], len(moved["messages"])) == (1, 1)
    async with shop.sessions() as session:
        listed = await list_customer_messages(session, viewed_at=at(7), account_id=shop.account_id)
    assert [item.message_id for item in listed] == [second, first]


# --- Cases and the shop's order numbers. --------------------------------------------------------


async def found(client: httpx2.AsyncClient, number: str, **params: Any) -> set[str]:
    page = await ask(client, CASES, order_number=number, limit=100, **params)
    assert page["total_count"] == len(page["items"])
    return {item["recovery_case_id"] for item in page["items"]}


async def test_a_case_is_found_by_the_number_of_its_shop(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    other: Shop,
) -> None:
    tag = uuid4().hex[:8]
    mine = str(await failed_case(shop, f"Ord-{tag}-1"))
    same = str(await failed_case(other, f"Ord-{tag}-1"))
    longer = str(await failed_case(shop, f"Ord-{tag}-10", "b"))
    without = str(await failed_case(shop, None, "c"))

    # The beginning is enough, in any case and with needless spaces, but not the middle.
    assert await found(client, f"Ord-{tag}-1") == {mine, same, longer}
    assert await found(client, f"  oRD-{tag}-10 ") == {longer}
    assert await found(client, tag) == set()
    assert await found(client, f"Ord-{tag}-1", account_id=shop.account_id) == {mine, longer}
    assert await found(client, f"Ord-{tag}-1", account_id=other.account_id) == {same}
    assert await found(client, f"Ord-{tag}-1", status="recovered") == set()

    page = await ask(client, CASES, account_id=shop.account_id, limit=100)
    assert page["total_count"] == 3
    rows = {item["recovery_case_id"]: item for item in page["items"]}
    assert set(rows) == {mine, longer, without}
    assert {item["account_id"] for item in rows.values()} == {shop.account_id}
    assert (rows[mine]["order_number"], rows[mine]["order_numbers"]) == (
        f"Ord-{tag}-1",
        [f"Ord-{tag}-1"],
    )
    assert (rows[without]["order_number"], rows[without]["order_numbers"]) == (None, [])
    pages = [
        await ask(client, CASES, account_id=shop.account_id, limit=1, offset=offset)
        for offset in range(3)
    ]
    assert {page["total_count"] for page in pages} == {3}
    assert len({page["items"][0]["recovery_case_id"] for page in pages}) == 3


@pytest.mark.parametrize("sign", ["%", "_", "/", "\\", "'", ":"])
async def test_signs_of_a_search_are_only_letters(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    sign: str,
) -> None:
    tag = uuid4().hex[:8]
    named = str(await failed_case(shop, f"{tag}{sign}7"))
    await failed_case(shop, f"{tag}X7", "b")

    assert await found(client, f"{tag}{sign}") == {named}
    assert await found(client, f"{tag}{sign}7") == {named}
    assert await found(client, sign, account_id=shop.account_id) == set()


async def test_every_number_of_a_purchase_with_several_orders_finds_its_case(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    other: Shop,
) -> None:
    tag = uuid4().hex[:8]
    case_id = str(await failed_case(shop, f"{tag}-main"))
    second = f"order_b{shop.order_id[-20:]}"
    await shop.webhook(
        "b", "failed", 2, order_id=second, extra={"notes": {"purchase_id": f"{tag}-main"}}
    )
    async with shop.sessions.begin() as session:
        joined = await session.scalar(select(Purchase).where(Purchase.provider_reference == second))
        assert joined is not None
        assert joined.joined_into_id is not None
        # The shop reported the second order under another number. One more report is of a shop
        # that has nothing to do with it, and one was never confirmed.
        for account_id, order_id, number, verified in (
            (shop.account_id, second, f"{tag}-reported", True),
            (other.account_id, second, f"{tag}-foreign", True),
            (shop.account_id, f"{second}x", f"{tag}-claimed", False),
        ):
            session.add(
                OrderRegistration(
                    provider="razorpay",
                    account_id=account_id,
                    provider_order_id=order_id,
                    merchant_reference=number,
                    amount_minor=AMOUNT,
                    currency="INR",
                    status="verified" if verified else "pending",
                    verified_at=at(3) if verified else None,
                    purchase_id=joined.id,
                    registered_at=at(3),
                    checking_since=at(3),
                    updated_at=at(3),
                )
            )
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == shop.payment_id("b"))
            .values(merchant_reference=f"{tag}-paid")
        )

    for ending in ("main", "reported", "paid"):
        assert await found(client, f"{tag}-{ending}") == {case_id}, ending
    for ending in ("foreign", "claimed"):
        assert await found(client, f"{tag}-{ending}") == set(), ending
    # Several fitting numbers are still one case.
    (row,) = (await ask(client, CASES, order_number=tag))["items"]
    assert row["order_number"] == f"{tag}-main"
    assert row["order_numbers"] == [f"{tag}-main", f"{tag}-reported", f"{tag}-paid"]


async def test_a_longer_page_needs_no_more_queries(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
) -> None:
    for name in ("a", "b", "c", "d"):
        await receipt(shop, await failed_case(shop, f"ORD-{name}", name), 2)
    asked: list[str] = []
    engine = shop.sessions.kw["bind"].sync_engine

    def count(_1: object, _2: object, statement: str, *_: object) -> None:
        asked.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        for path in (CASES, RECEIPTS):
            numbers = []
            for limit in (1, 4):
                asked.clear()
                await ask(client, path, account_id=shop.account_id, limit=limit)
                numbers.append(len(asked))
            assert numbers[0] == numbers[1], path
    finally:
        event.remove(engine, "before_cursor_execute", count)


# --- Totals of a period. ------------------------------------------------------------------------


async def test_a_purchase_belongs_to_the_period_of_its_first_ledger_entry(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
) -> None:
    before = await ask(client, SUMMARY)
    case_id = str(await recovered(shop, 5))
    # The refund an hour later moves the time that the ledger shows, and lowers the amount.
    await refund(shop, 100_000, 65)

    async def of(since: float | None, until: float | None) -> tuple[int, int, list[str]]:
        period = {
            name: at(minute).isoformat()
            for name, minute in (("since", since), ("until", until))
            if minute is not None
        }
        summary = await ask(client, SUMMARY, **period)
        listed = await ask(client, LEDGER, entry="recovered", limit=100, **period)
        assert summary["period_basis"] == listed["period_basis"] == "first_ledger_entry"
        assert (summary["since"], summary["until"]) == (listed["since"], listed["until"])
        assert (
            sum(item["amount_minor"] for item in listed["items"])
            == (summary["verified_recovered_minor"])
        )
        assert len(listed["items"]) == summary["recovered_case_count"]
        counted = summary["evidence"]["recovered"]["purchases"]
        assert sum(counted.values()) == summary["recovered_case_count"]
        return (
            summary["verified_recovered_minor"],
            summary["recovered_case_count"],
            [item["recovery_case_id"] for item in listed["items"]],
        )

    (item,) = [
        item
        for item in (await ask(client, LEDGER, entry="recovered", limit=100))["items"]
        if item["recovery_case_id"] == case_id
    ]
    first, moved = (datetime.fromisoformat(item[n]) for n in ("first_recorded_at", "occurred_at"))
    assert (first, moved) == (at(5), at(65))

    kept = (AMOUNT - 100_000, 1, [case_id])
    nothing: tuple[int, int, list[str]] = (0, 0, [])
    # The beginning belongs to a period, its end does not.
    assert await of(5, 6) == kept
    assert await of(4, 5) == nothing
    assert await of(4, 5.001) == kept
    assert await of(5.001, 60) == nothing
    assert await of(60, 70) == nothing
    # Without an end, and with one hour that another time zone calls differently.
    assert (await of(5, None))[2] == [case_id]
    indian = await ask(
        client, SUMMARY, since="2026-08-26T20:35:00+05:30", until="2026-08-26T20:36:00+05:30"
    )
    assert indian["verified_recovered_minor"] == AMOUNT - 100_000
    assert indian["since"] == "2026-08-26T15:05:00Z"

    after = await ask(client, SUMMARY)
    assert after["verified_recovered_minor"] - before["verified_recovered_minor"] == (
        AMOUNT - 100_000
    )


async def test_what_is_only_known_for_now_is_no_zero_in_a_period(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
) -> None:
    await failed_case(shop)

    now = await ask(client, SUMMARY)
    past = await ask(client, SUMMARY, since=at(0).isoformat(), until=at(60).isoformat())

    assert now["revenue_at_risk_minor"] >= AMOUNT
    assert (now["not_available"], now["since"], now["until"], now["period_basis"]) == (
        {},
        None,
        None,
        None,
    )
    assert set(past["not_available"]) == NOT_FOR_A_PERIOD
    assert set(past["not_available"].values()) == {"only_known_for_now"}
    assert {name for name, value in past.items() if value is None} >= NOT_FOR_A_PERIOD
    assert (past["verified_recovered_minor"], past["evidence_kind"]) == (0, None)
    assert set(past["evidence"]) == {"recovered", "paid_while_address_open", "link_withdrawn"}
    assert set(now["evidence"]) == set(past["evidence"]) | {"at_risk", "possible_double_payment"}


async def test_a_withdrawn_link_has_a_period_too(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
) -> None:
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("b", "captured", 4)
    await shop.guard(case_id, 5)
    assert await shop.reconcile(case_id, action_id, 6) == "duplicate_collection_prevented"
    (item,) = [
        item
        for item in (await ask(client, LEDGER, entry="link_withdrawn", limit=100))["items"]
        if item["recovery_case_id"] == str(case_id)
    ]
    period = {"since": item["first_recorded_at"], "until": at(600).isoformat()}

    summary = await ask(client, SUMMARY, **period)
    listed = await ask(client, LEDGER, entry="link_withdrawn", **period)

    assert summary["duplicate_collection_prevented_minor"] == AMOUNT
    assert summary["link_withdrawn_count"] == len(listed["items"]) == 1
    before = {"until": item["first_recorded_at"]}
    assert (await ask(client, SUMMARY, **before))["link_withdrawn_count"] == 0


async def test_a_period_needs_a_side_and_a_time_zone() -> None:
    for sides in ((None, None), (datetime(2026, 8, 26), None), (at(1), at(1))):  # noqa: DTZ001
        with pytest.raises(ValueError, match="period"):
            Period(*sides)
    assert Period(None, at(1)).until == at(1).astimezone(UTC)


async def test_totals_without_a_period_ask_what_they_asked_before(shop: Shop) -> None:  # noqa: F811
    """No condition and no time of a period gets into the query of a total of today."""
    asked: list[str] = []
    engine = shop.sessions.kw["bind"].sync_engine

    def keep(_1: object, _2: object, statement: str, *_: object) -> None:
        asked.append(statement)

    event.listen(engine, "before_cursor_execute", keep)
    try:
        async with shop.sessions() as session:
            await load_recovery_dashboard_summary(session, currency="INR")
    finally:
        event.remove(engine, "before_cursor_execute", keep)
    totals = [statement for statement in asked if "sum(anon_1.amount_minor)" in statement]
    assert len(totals) == 5
    assert not any("recovery_outcome_observations" in statement for statement in totals)
    assert all(statement.rstrip().endswith("AS anon_1") for statement in totals)


# --- Where the evidence comes from. -------------------------------------------------------------


async def kind_of(client: httpx2.AsyncClient, shop: Shop, case_id: UUID) -> str:  # noqa: F811
    page = await ask(client, CASES, account_id=shop.account_id, limit=100)
    (kind,) = [
        item["evidence_kind"] for item in page["items"] if item["recovery_case_id"] == str(case_id)
    ]
    return str(kind)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("controlled_synthetic", "simulated_events"),
        (" Synthetic_Test_Fixture ", "simulated_events"),
        ("razorpay_api_verification", "provider_events"),
        # A mark that nobody knows, or an empty one, is no signature of Razorpay.
        ("somebody_wrote_this", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
async def test_a_case_says_where_its_payments_come_from(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    source: str | None,
    expected: str,
) -> None:
    case_id = await failed_case(shop)
    assert await kind_of(client, shop, case_id) == "provider_events"

    await mark_events(shop, "a", source)
    assert await kind_of(client, shop, case_id) == expected

    # A second payment that Razorpay reported does not make the first one real.
    await shop.webhook("b", "failed", 2)
    second = "provider_events" if expected == "provider_events" else "mixed"
    assert await kind_of(client, shop, case_id) == second


async def test_only_a_run_of_the_payment_lab_is_called_test_mode(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    other: Shop,
) -> None:
    await shop.add_lab_run()
    lab = await recovered(shop)
    # The payment on our link has another order. One purchase is still paid with one key.
    await refund(shop, 100_000, 6)
    plain = await recovered(other)
    assert await kind_of(client, shop, lab) == "razorpay_test"
    assert await kind_of(client, other, plain) == "provider_events"

    outcomes = await ask(client, OUTCOMES, limit=100)
    kinds = {item["recovery_case_id"]: item["evidence_kind"] for item in outcomes["items"]}
    assert (kinds[str(lab)], kinds[str(plain)]) == ("razorpay_test", "provider_events")
    period = {"since": at(5).isoformat(), "until": at(5.5).isoformat()}
    summary = await ask(client, SUMMARY, **period)
    assert summary["evidence"]["recovered"] == {
        "evidence_kind": "mixed",
        "purchases": {"razorpay_test": 1, "provider_events": 1},
    }
    assert summary["evidence_kind"] == "mixed"
    listed = await ask(client, LEDGER, entry="recovered", **period)
    assert {item["recovery_case_id"]: item["evidence_kind"] for item in listed["items"]} == {
        str(lab): "razorpay_test",
        str(plain): "provider_events",
    }

    # A made-up payment stays made up, also with a run beside it.
    await mark_events(shop, "a", "controlled_synthetic")
    await mark_events(shop, "link", "controlled_synthetic")
    assert await kind_of(client, shop, lab) == "simulated_events"


async def test_a_receipt_says_the_same_as_its_case_after_orders_are_joined(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
) -> None:
    case_id = await failed_case(shop)
    await shop.webhook("b", "captured", 0.5, order_id=second_order(shop))
    await receipt(shop, case_id, 2)
    async with shop.sessions.begin() as session:
        paid = await session.scalar(
            select(Purchase).where(Purchase.provider_reference == second_order(shop))
        )
        assert paid is not None
        assert await issue_purchase_receipt(session, purchase_id=paid.id, issued_at=at(3))

    async def kinds() -> dict[bool, tuple[str, str | None]]:
        """The receipt of the case and the one without a case."""
        listed = await ask(client, RECEIPTS, account_id=shop.account_id)
        assert listed["total_count"] == 2
        return {
            item["recovery_case_id"] == str(case_id): (item["evidence_kind"], item["order_number"])
            for item in listed["receipts"]
        }

    assert await kinds() == {True: ("provider_events", None), False: ("provider_events", None)}

    await learn_shop_number(shop, "a", 5)
    await learn_shop_number(shop, "b", 5)
    await mark_events(shop, "b", "controlled_synthetic")
    number = f"P-{shop.order_id[-20:]}"
    # The join is agreed and the payments are not moved yet. Then they are.
    for _ in range(2):
        assert await kind_of(client, shop, case_id) == "mixed"
        assert await kinds() == {True: ("mixed", number), False: ("mixed", number)}
        await settle(shop, 6)

    # While the next join waits, a receipt is two steps away from its purchase.
    await shop.webhook("c", "failed", 7, order_id=f"order_third_{shop.order_id[-20:]}")
    await mark_events(shop, "c", "somebody_wrote_this")
    await mark_events(shop, "b", "razorpay_api_verification")
    assert set((await kinds()).values()) == {("provider_events", number)}
    root, last = await root_of(shop, "a"), await root_of(shop, "c")
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.id == root.id)
            .values(joined_into_id=last.id, joined_at=None)
        )
    assert await kind_of(client, shop, case_id) == "mixed"
    assert {kind for kind, _ in (await kinds()).values()} == {"mixed"}


async def test_an_ordinary_order_beside_a_lab_order_is_not_called_test_mode(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
    other: Shop,
) -> None:
    await shop.add_lab_run()
    _, foreign_action = await other.case_with_link()
    await shop.webhook("a", "failed", 0, extra=shop_number(shop))
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    case_id = opened.recovery_case.id
    assert await kind_of(client, shop, case_id) == "razorpay_test"

    await shop.webhook("b", "failed", 2, order_id=second_order(shop), extra=shop_number(shop))
    assert await kind_of(client, shop, case_id) == "mixed"

    # Everybody can write the ID of an action. This one is of another purchase.
    async def names(action_id: UUID | None) -> None:
        async with shop.sessions.begin() as session:
            await session.execute(
                update(PaymentAttempt)
                .where(PaymentAttempt.provider_payment_id == shop.payment_id("b"))
                .values(recovery_action_id=action_id)
            )

    await names(foreign_action)
    assert await kind_of(client, shop, case_id) == "mixed"
    # A payment on our own link for this purchase was made with the key of the run.
    action_id = await shop.plan(case_id, 3)
    await names(action_id)
    assert await kind_of(client, shop, case_id) == "razorpay_test"
    # The order of the link says it too, without a note.
    await names(None)
    assert await kind_of(client, shop, case_id) == "mixed"
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(RecoveryAction.id == action_id)
            .values(provider_order_id=second_order(shop))
        )
    assert await kind_of(client, shop, case_id) == "razorpay_test"


async def test_the_evidence_of_double_payments_reads_each_purchase_once(
    client: httpx2.AsyncClient,
    shop: Shop,  # noqa: F811
) -> None:
    """With many open double payments the summary took seconds: the total was computed again for
    each kind of payment, each time with the first case of every purchase."""
    before = await ask(client, SUMMARY)
    await shop.webhook("a", "captured", 0, extra=shop_number(shop))
    await shop.webhook("b", "captured", 1, order_id=second_order(shop), extra=shop_number(shop))
    await mark_events(shop, "b", "controlled_synthetic")
    asked: list[str] = []
    engine = shop.sessions.kw["bind"].sync_engine

    def keep(_1: object, _2: object, statement: str, *_: object) -> None:
        asked.append(statement)

    event.listen(engine, "before_cursor_execute", keep)
    try:
        summary = await ask(client, SUMMARY)
    finally:
        event.remove(engine, "before_cursor_execute", keep)

    counted = summary["evidence"]["possible_double_payment"]["purchases"]
    earlier = before["evidence"]["possible_double_payment"]["purchases"]
    assert counted["mixed"] == earlier.get("mixed", 0) + 1
    evidence = [statement for statement in asked if "array_agg" in statement]
    assert len(evidence) == 5
    assert all(statement.startswith("WITH asked AS") for statement in evidence)
    # The payment of the first case is asked for, except where every purchase has its payments.
    of_a_case = [
        statement for statement in evidence if "recovery_cases.payment_attempt_id" in statement
    ]
    assert len(of_a_case) == 4
