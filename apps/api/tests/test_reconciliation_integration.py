"""The second calculation of the money finds planted faults, says what it cannot know, and changes
nothing.

Real services against PostgreSQL with a simulated Razorpay. Each fault is written straight into the
stored result, past the services and the guards of the database, as a fault of our own code or a
change by hand would be. The raw events stay as they are.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.db.models.recovery_stop import RecoveryStop
from app.main import create_app
from app.reconciliation import Verdict, check_page, compare, read_only
from app.reconciliation import check as check_module
from app.reconciliation.money import Doubt
from app.reconciliation.report import MEANING
from app.services import recovery_invariant_monitor
from app.services.recovery_invariant_monitor import MoneyRound, monitor_recovery_invariants
from tests.money_check import codes, findings, money_of, no_difference
from tests.test_missing_payments_integration import paid_link
from tests.test_original_order_recovery_integration import World, ready, world
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_refund_finality_integration import (
    link_order,
    one_round,
    recovered_and_told,
    refund,
)

__all__ = ["ready", "shop", "world"]
LATER = 60 * 24 * 3
# What the check compares and must never change.
MONEY_TABLES = (
    "webhook_events",
    "payment_attempts",
    "payment_state_transitions",
    "payment_refund_notices",
    "purchases",
    "recovery_cases",
    "recovery_actions",
    "recovery_outcomes",
    "recovery_credits",
    "resume_sessions",
    "merchant_deliveries",
    "recovery_receipts",
    "recovery_approvals",
)


async def change(shop: Shop, *statements: str, **values: Any) -> None:
    """Write past the guards of the database, as only a fault or a person with full rights can."""
    names = {name: shop.payment_id(name) for name in ("a", "b", "link")}
    known = {
        "account": shop.account_id,
        "purchase": (await shop.purchase()).id,
        "less": AMOUNT - 100,
        **names,
        **values,
    }
    async with shop.sessions.begin() as session:
        await session.execute(text("SET LOCAL session_replication_role = replica"))
        for statement in statements:
            query = text(statement)
            used = {name: known[name] for name in query._bindparams}
            result = await session.execute(query, used)
            assert getattr(result, "rowcount", 1) > 0, f"nothing was changed: {statement}"


async def fingerprint(shop: Shop) -> dict[str, str]:
    async with shop.sessions() as session:
        return {
            table: await session.scalar(
                text(
                    f"SELECT md5(coalesce(string_agg(t::text, '' ORDER BY id), '')) FROM {table} t"
                )
            )
            or ""
            for table in MONEY_TABLES
        }


# --- Stories that are right. --------------------------------------------------------------------


async def on_the_link(shop: Shop) -> None:
    await paid_link(shop)
    await shop.webhook("link", "captured", 12.5, order_id=link_order(shop))
    await one_round(shop, 13)


async def on_the_link_and_returned(shop: Shop) -> None:
    await on_the_link(shop)
    await refund(shop, "link", "processed", 17, made=16, order_id=link_order(shop))
    await one_round(shop, 18)


async def twice(shop: Shop) -> None:
    await on_the_link(shop)
    await shop.webhook("b", "captured", 14)
    await one_round(shop, 15)


async def beside_another_purchase(shop: Shop) -> None:
    await on_the_link(shop)
    await shop.webhook("other", "failed", 6, order_id=f"order_other_{shop.order_id[-20:]}")


@pytest.mark.asyncio
@pytest.mark.parametrize("story", [on_the_link, on_the_link_and_returned, twice])
async def test_a_right_story_matches(shop: Shop, story: Callable[[Shop], Awaitable[None]]) -> None:
    await story(shop)
    (check,) = await no_difference(shop, LATER)
    assert check.verdict is Verdict.MATCHES and check.findings == ()
    assert check.paid_minor == (2 * AMOUNT if story is twice else AMOUNT)
    assert check.returned_minor == (AMOUNT if story is on_the_link_and_returned else 0)
    assert check.credited_minor == AMOUNT


@pytest.mark.asyncio
async def test_a_payment_on_the_original_order_matches(ready: World) -> None:
    await recovered_and_told(ready)
    (check,) = await no_difference(ready.shop, LATER)
    assert check.verdict is Verdict.MATCHES
    assert (check.paid_minor, check.returned_minor, check.credited_minor) == (AMOUNT, 0, AMOUNT)


# --- Planted faults. ----------------------------------------------------------------------------

MINE = "(SELECT id FROM purchases WHERE account_id = :account)"
LEDGER = f"""UPDATE recovery_outcomes SET {{}} WHERE recovery_case_id IN
    (SELECT id FROM recovery_cases WHERE purchase_id IN {MINE})"""
CREDIT = f"UPDATE recovery_credits SET {{}} WHERE purchase_id IN {MINE}"
PAYMENT = "UPDATE payment_attempts SET {} WHERE provider_payment_id = :{}"
PURCHASE = "UPDATE purchases SET {} WHERE id = :purchase"
RESULT = """UPDATE merchant_deliveries SET message = message || {}
    WHERE kind = 'purchase.result' AND account_id = :account"""


@dataclass(frozen=True)
class Fault:
    name: str
    # What the check must call it.
    code: str
    statements: tuple[str, ...]
    story: Callable[[Shop], Awaitable[None]] | None = on_the_link


# ``story=None``: the payment came on the original order of the shop.
LEDGER_FAULTS = (
    Fault(
        "too little in the ledger",
        "credit_amount_differs",
        (LEDGER.format("gross_recovered_minor = :less"),),
    ),
    Fault("another currency", "credit_amount_differs", (LEDGER.format("currency = 'USD'"),)),
    Fault(
        "a return that never was",
        "credit_returned_amount_differs",
        (LEDGER.format("status = 'reversed', reversed_minor = 100"),),
    ),
    Fault(
        "a return that is overlooked",
        "credit_returned_amount_differs",
        (LEDGER.format("status = 'recovered', reversed_minor = 0"),),
        on_the_link_and_returned,
    ),
    Fault(
        "a return that is only half taken back",
        "credit_returned_amount_differs",
        (LEDGER.format("reversed_minor = :less"),),
        on_the_link_and_returned,
    ),
    Fault(
        "the entry is lost",
        "credit_missing",
        (
            f"""DELETE FROM recovery_outcomes WHERE recovery_case_id IN
            (SELECT id FROM recovery_cases WHERE purchase_id IN {MINE})""",
        ),
    ),
    Fault(
        "a prevented second payment that never was",
        "prevented_without_other_payment",
        (
            LEDGER.format(
                "status = 'duplicate_collection_prevented', gross_recovered_minor = 0, "
                "attribution = 'late_authorization_safety', "
                "duplicate_collection_prevented_minor = original_amount_minor"
            ),
        ),
    ),
    Fault(
        "a recovery that the customer paid without us",
        "credit_for_payment_not_through_us",
        (PURCHASE.format("paid_provider_payment_id = :b, possible_double_payment_id = :link"),),
        twice,
    ),
    Fault(
        "a recovery by the payment that failed",
        "credit_without_payment",
        (PURCHASE.format("paid_provider_payment_id = :a"),),
    ),
    Fault(
        "a prevented second payment of another amount",
        "prevented_amount_differs",
        (
            LEDGER.format(
                "status = 'duplicate_collection_prevented', gross_recovered_minor = 0, "
                "attribution = 'late_authorization_safety', "
                "duplicate_collection_prevented_minor = :less"
            ),
        ),
        twice,
    ),
    Fault(
        "one payment in the ledger twice",
        "payment_credited_twice",
        (
            f"""INSERT INTO recovery_cases SELECT (jsonb_populate_record(c, jsonb_build_object(
            'id', CAST(:new_case AS uuid), 'case_key', CAST(:new_case AS text),
            'payment_attempt_id',
            (SELECT id FROM payment_attempts WHERE provider_payment_id = :b)))).*
            FROM recovery_cases c WHERE purchase_id IN {MINE}""",
            f"""INSERT INTO recovery_outcomes SELECT (jsonb_populate_record(o, jsonb_build_object(
            'id', gen_random_uuid(), 'recovery_case_id', CAST(:new_case AS uuid)))).*
            FROM recovery_outcomes o JOIN recovery_cases c ON c.id = o.recovery_case_id
            WHERE c.purchase_id IN {MINE}""",
        ),
        None,
    ),
    Fault(
        "a credit of another amount",
        "credit_amount_differs",
        (CREDIT.format("amount_minor = :less"),),
        None,
    ),
    Fault(
        "a credit for the payment that failed",
        "credit_without_payment",
        (CREDIT.format("provider_payment_id = :a"),),
        None,
    ),
    Fault(
        "a credit that names the wrong way",
        "credit_basis_differs",
        (CREDIT.format("basis = 'paid_while_address_open'"),),
        None,
    ),
    Fault(
        "the credit is lost",
        "credit_missing",
        (f"DELETE FROM recovery_credits WHERE purchase_id IN {MINE}",),
        None,
    ),
)
OTHER_FAULTS = (
    Fault(
        "a wrong amount of the payment",
        "payment_amount_differs",
        (PAYMENT.format("amount_minor = :less", "link"),),
    ),
    Fault(
        "the payment is not counted",
        "payment_not_counted",
        (PAYMENT.format("current_state = 'authorized'", "link"),),
    ),
    Fault(
        "the failed payment is counted",
        "payment_without_success",
        (PAYMENT.format("current_state = 'captured', recovery_eligible = false", "a"),),
    ),
    Fault(
        "money that never went back",
        "returned_amount_differs",
        (PAYMENT.format("amount_refunded_minor = 100", "link"),),
    ),
    Fault(
        "a refund that nobody started",
        "started_refund_amount_differs",
        (PAYMENT.format("refund_started_minor = 100", "link"),),
    ),
    Fault(
        "doubt where there is none",
        "unclear_refund_amount_differs",
        (
            PAYMENT.format(
                "refund_unclear_minor = 100, refund_unclear_reason = 'total_went_down'", "link"
            ),
        ),
    ),
    Fault(
        "the payment lies in another purchase",
        "payment_in_another_purchase",
        (
            PAYMENT.format(
                f"""purchase_id = (SELECT id FROM purchases WHERE id IN {MINE}
                AND id <> :purchase AND joined_into_id IS NULL LIMIT 1)""",
                "link",
            ),
        ),
        beside_another_purchase,
    ),
    Fault(
        "the purchase is called paid by the payment that failed",
        "purchase_paid_without_payment",
        (PURCHASE.format("paid_provider_payment_id = :a"),),
    ),
    Fault(
        "the purchase is called unpaid",
        "purchase_unpaid_with_payment",
        (
            PURCHASE.format(
                "status = 'unpaid', paid_at = NULL, paid_source = NULL, "
                "paid_provider_payment_id = NULL, paid_recovery_case_id = NULL"
            ),
        ),
    ),
    Fault(
        "a second payment that never was",
        "double_payment_marked_without_second_payment",
        (PURCHASE.format("possible_double_payment_at = paid_at, possible_double_payment_id = :a"),),
    ),
    Fault(
        "nobody is warned of the second payment",
        "double_payment_not_marked",
        (PURCHASE.format("possible_double_payment_at = NULL, possible_double_payment_id = NULL"),),
        twice,
    ),
    Fault(
        "the shop was told another amount",
        "result_to_shop_differs",
        (RESULT.format("""jsonb_build_object('amount_minor', CAST(:less AS bigint))"""),),
        None,
    ),
    Fault(
        "the shop was told of the payment that failed",
        "result_to_shop_differs",
        (RESULT.format("""jsonb_build_object('payment_id', CAST(:a AS text))"""),),
        None,
    ),
)


FAULTS = (*LEDGER_FAULTS, *OTHER_FAULTS)


async def find_planted(shop: Shop, fault: Fault) -> None:
    before = await no_difference(shop, LATER)
    await change(shop, *fault.statements, new_case=str(uuid4()))
    stored = await fingerprint(shop)

    after = await money_of(shop, LATER)
    assert fault.code in codes(after, Verdict.DIFFERENCE), findings(after)
    # The calculation reads only the events, so the fault did not change it.
    assert {(c.paid_minor, c.returned_minor) for c in after} == {
        (c.paid_minor, c.returned_minor) for c in before
    }
    for item in findings(after, Verdict.DIFFERENCE):
        assert item.calculated and item.stored and item.about
    assert await fingerprint(shop) == stored, "a difference is told and never corrected"


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [f for f in FAULTS if f.story], ids=lambda fault: fault.name)
async def test_a_planted_fault_behind_a_link_is_found(shop: Shop, fault: Fault) -> None:
    assert fault.story is not None
    await fault.story(shop)
    await find_planted(shop, fault)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [f for f in FAULTS if not f.story], ids=lambda fault: fault.name)
async def test_a_planted_fault_on_the_original_order_is_found(ready: World, fault: Fault) -> None:
    await recovered_and_told(ready)
    await find_planted(ready.shop, fault)


def test_every_kind_of_difference_is_planted_and_ten_in_the_ledger() -> None:
    assert len({fault.name for fault in LEDGER_FAULTS}) >= 10
    assert {fault.code for fault in FAULTS} == {str(code) for code in compare.Difference}


# --- What cannot be known. ----------------------------------------------------------------------


async def forget(shop: Shop, *names: str) -> None:
    """The raw events of these payments are gone, and what is stored about them stays."""
    for name in names:
        await change(
            shop,
            """DELETE FROM webhook_events
            WHERE payload #>> '{payload,payment,entity,id}' = :gone""",
            gone=shop.payment_id(name),
        )


@pytest.mark.asyncio
async def test_a_payment_without_its_events_is_never_called_right(shop: Shop) -> None:
    await on_the_link(shop)
    await forget(shop, "link")
    (check,) = await money_of(shop, LATER)
    assert check.verdict is Verdict.CANNOT_BE_CHECKED, check.findings
    assert "payment_not_in_events" in codes([check])
    assert check.paid_minor == 0
    await forget(shop, "a")
    (check,) = await money_of(shop, LATER)
    assert check.verdict is Verdict.CANNOT_BE_CHECKED
    assert "no_events_of_this_purchase" in codes([check])


@pytest.mark.asyncio
async def test_a_told_recovery_without_its_events_is_never_called_right(ready: World) -> None:
    await recovered_and_told(ready)
    await forget(ready.shop, "b")
    (check,) = await money_of(ready.shop, LATER)
    assert check.verdict is Verdict.CANNOT_BE_CHECKED, check.findings


@pytest.mark.asyncio
async def test_no_single_missing_event_ever_leads_to_right(shop: Shop) -> None:
    """Without the event of a refund the stored refund has no support. That is a difference, and
    a person looks. It is not called right."""
    await on_the_link_and_returned(shop)
    async with shop.sessions() as session:
        events = (
            await session.execute(
                text(
                    """SELECT id, event_type FROM webhook_events
                    WHERE payload #>> '{payload,payment,entity,id}' IN (:a, :link)"""
                ),
                {"a": shop.payment_id("a"), "link": shop.payment_id("link")},
            )
        ).all()
    assert len(events) == 3
    verdicts = {}
    for event_id, kind in events:
        async with shop.sessions() as session:
            # Nothing of this is kept. The check looks from inside the same transaction.
            await session.execute(text("SET LOCAL session_replication_role = replica"))
            await session.execute(
                text("DELETE FROM webhook_events WHERE id = :id"), {"id": event_id}
            )
            page = await check_page(
                await session.connection(), account_id=shop.account_id, checked_at=at(LATER)
            )
            verdicts[kind] = page.checks[0].verdict
            await session.rollback()
    assert verdicts == {
        "payment.failed": Verdict.CANNOT_BE_CHECKED,
        # The refund says too that the payment was paid.
        "payment.captured": Verdict.MATCHES,
        "refund.processed": Verdict.DIFFERENCE,
    }


@pytest.mark.asyncio
async def test_events_that_exclude_each_other_are_not_decided(shop: Shop) -> None:
    await on_the_link(shop)
    await change(
        shop,
        """UPDATE webhook_events
        SET payload = jsonb_set(payload, '{payload,payment,entity,amount}', '5')
        WHERE payload #>> '{payload,payment,entity,id}' = :link""",
    )
    await refund(shop, "link", "processed", 17, made=16, order_id=link_order(shop))
    (check,) = await money_of(shop, LATER)
    assert "events_disagree_about_the_payment" in codes([check])
    assert check.verdict is not Verdict.MATCHES


@pytest.mark.asyncio
async def test_work_in_progress_is_no_difference_and_not_right(shop: Shop) -> None:
    """The events are a moment old and nothing was done with them yet."""
    await on_the_link(shop)
    await change(
        shop,
        *LEDGER_FAULTS[0].statements,
        "UPDATE webhook_events SET first_received_at = :now WHERE account_id = :account",
        now=at(100),
    )
    (early,) = await money_of(shop, 105, settle_minutes=15)
    assert early.verdict is Verdict.CANNOT_BE_CHECKED
    assert "work_not_finished" in codes([early])
    (late,) = await money_of(shop, 116, settle_minutes=15)
    assert late.verdict is Verdict.DIFFERENCE


# --- Shops, purchases and the promise to only read. ---------------------------------------------


@pytest.mark.asyncio
async def test_postgresql_refuses_every_change_during_the_check(shop: Shop) -> None:
    await on_the_link(shop)
    async with read_only(shop.sessions) as connection:
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await connection.execute(text("UPDATE purchases SET version = version + 1"))


@pytest.mark.asyncio
async def test_pages_name_each_purchase_once_and_only_of_the_asked_shop(shop: Shop) -> None:
    await beside_another_purchase(shop)
    everything = {check.purchase_id for check in await money_of(shop, LATER)}
    assert len(everything) == 2
    seen, after = [], None
    async with read_only(shop.sessions) as connection:
        while True:
            page = await check_page(
                connection, account_id=shop.account_id, checked_at=at(LATER), after=after, size=1
            )
            seen += [check.purchase_id for check in page.checks]
            after = page.next_after
            if after is None:
                break
        nobody = await check_page(connection, account_id="acc_nobody", checked_at=at(LATER))
    assert len(seen) == 2 and set(seen) == everything
    assert nobody.checks == ()


@pytest.mark.asyncio
async def test_an_event_of_another_shop_says_nothing_here(shop: Shop) -> None:
    await on_the_link(shop)
    await change(
        shop,
        """UPDATE webhook_events
        SET payload = jsonb_set(payload, '{account_id}', '"acc_somebody"')
        WHERE payload #>> '{payload,payment,entity,id}' = :link""",
    )
    (check,) = await money_of(shop, LATER)
    assert check.paid_minor == 0 and check.verdict is Verdict.CANNOT_BE_CHECKED
    assert "payment_not_in_events" in codes([check])


@pytest.mark.asyncio
async def test_a_purchase_that_breaks_the_check_hides_no_other(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await beside_another_purchase(shop)
    first = (await shop.purchase()).id
    good = check_module.check_facts

    def breaks_once(facts: Any, **rest: Any) -> Any:
        if facts.stored.root["id"] == first:
            raise KeyError("a fault of the check itself")
        return good(facts, **rest)

    monkeypatch.setattr(check_module, "check_facts", breaks_once)
    found = {check.purchase_id: check for check in await money_of(shop, LATER)}
    assert codes([found.pop(first)]) == {"check_failed"}
    assert [check.verdict for check in found.values()] == [Verdict.MATCHES]


@pytest.mark.asyncio
async def test_a_strange_event_is_told_and_hides_no_other_purchase(shop: Shop) -> None:
    await beside_another_purchase(shop)
    await change(
        shop,
        """UPDATE webhook_events
        SET payload = jsonb_set(payload, '{payload,payment,entity,status}', '["captured"]')
        WHERE payload #>> '{payload,payment,entity,id}' = :link""",
    )
    found = {check.purchase_id: check for check in await money_of(shop, LATER)}
    broken = found.pop((await shop.purchase()).id)
    assert broken.verdict is Verdict.CANNOT_BE_CHECKED
    assert "event_unreadable" in codes([broken])
    assert [check.verdict for check in found.values()] == [Verdict.MATCHES]


# --- A person hears of it. ----------------------------------------------------------------------


async def stops_of(shop: Shop) -> list[RecoveryStop]:
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(RecoveryStop).where(RecoveryStop.account_id == shop.account_id)
            )
        )


async def whole_round(shop: Shop, money: MoneyRound) -> list[str]:
    """Until every purchase had its turn. Other tests may have left some in the database."""
    found: list[str] = []
    for _ in range(1_000):
        found += [
            item.code
            for item in await monitor_recovery_invariants(
                shop.sessions, checked_at=at(LATER), money=money
            )
            if item.account_id == shop.account_id
        ]
        if money.after is None:
            return found
    raise AssertionError("the round never ends")


@pytest.mark.asyncio
async def test_a_difference_pauses_recovery_until_a_person_has_looked(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await beside_another_purchase(shop)
    monkeypatch.setattr(recovery_invariant_monitor, "PURCHASES_AT_ONCE", 1)
    assert await whole_round(shop, MoneyRound()) == []
    assert await stops_of(shop) == []

    await change(shop, *LEDGER_FAULTS[0].statements)
    stored = await fingerprint(shop)
    money = MoneyRound()
    assert await whole_round(shop, money) == ["money_credit_amount_differs"]
    assert money.metrics()["money_differences"] >= 1
    (stop,) = await stops_of(shop)
    assert stop.activated_by == "invariant-monitor"
    assert "money_credit_amount_differs" in stop.reason
    assert str((await shop.purchase()).id) in stop.reason
    assert await fingerprint(shop) == stored, "the ledger is as wrong as before"
    # The same fault adds no second stop.
    await whole_round(shop, money)
    assert len(await stops_of(shop)) == 1


@pytest.mark.asyncio
async def test_what_cannot_be_checked_is_counted_and_stops_nobody(shop: Shop) -> None:
    await on_the_link(shop)
    await forget(shop, "link")
    money = MoneyRound()
    assert await whole_round(shop, money) == []
    assert await stops_of(shop) == []
    assert money.metrics()["money_cannot_be_checked"] >= 1


# --- What a person can read. --------------------------------------------------------------------

REVIEWER = "reviewer-token-of-this-test-000000000000"


@pytest.mark.asyncio
async def test_a_reviewer_reads_the_evidence_of_one_shop(shop: Shop) -> None:
    await on_the_link(shop)
    await change(shop, *LEDGER_FAULTS[0].statements)
    purchase_id = (await shop.purchase()).id
    app = create_app()
    settings = get_settings().model_copy(update={"reviewer_access_token": SecretStr(REVIEWER)})
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_session_factory] = lambda: shop.sessions
    path, reviewer = "/recovery/money-check", {"X-ReclaimRail-Reviewer-Token": REVIEWER}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as web:

        async def ask(code: int = 200, **params: Any) -> Any:
            answer = await web.get(path, params=params, headers=reviewer)
            assert answer.status_code == code, answer.text
            return answer.json()

        assert (await web.get(path, params={"account_id": shop.account_id})).status_code == 401
        page = await ask(account_id=shop.account_id)
        one = await ask(account_id=shop.account_id, purchase_id=str(purchase_id))
        await ask(404, account_id="acc_nobody", purchase_id=str(purchase_id))
        await ask(404, account_id=shop.account_id, purchase_id=str(uuid4()))
        await ask(422)
        assert (await ask(account_id="acc_nobody"))["checks"] == []
    assert page["verdicts"] == {"matches": 0, "difference": 1, "cannot_be_checked": 0}
    assert "same stored raw events" in page["limit"]
    assert page["checks"] == one["checks"], "the same events give the same evidence"
    (check,) = one["checks"]
    (item,) = check["findings"]
    assert (item["verdict"], item["code"]) == ("difference", "credit_amount_differs")
    assert str(AMOUNT) in item["calculated"] and str(AMOUNT - 100) in item["stored"]
    assert item["event_ids"] and len(check["evidence_sha256"]) == 64
    assert "@" not in str(check) and "+91" not in str(check), "no word about the customer"


def test_every_code_has_a_sentence_for_a_person() -> None:
    known = {*compare.Difference, *compare.Unknown, *Doubt}
    assert set(MEANING) == known
    assert all(text.endswith(".") for text in MEANING.values())
