"""The eight situations every shop meets, with the sample shop and all processes (EFF-09, AR-12).

One product, one shop, eight tests. Razorpay is a stand-in on this computer, so nothing here says
how Razorpay behaves. What waits for batch A4 is named in the test of its row.
"""

import asyncio
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.routes.customer_messages import message_signature
from app.core.config import get_settings
from app.domain.purchase_endings.reports import StopReason, why_not_to_ask
from app.services.purchase_ending_service import (
    PurchaseKey,
    PurchaseReportsInMemory,
    load_standing,
)
from tests.purchase_status_entry import PATH, entry
from tests.simulated_razorpay import signature_of
from tests.test_migration_upgrade_integration import Copy
from tests.test_whole_way_integration import (
    ACCOUNT,
    EARLIER,
    SHARED,
    WEBHOOK_SECRET,
    Everything,
    wait_for,
    whole_product,
)

OPERATOR = "operator-secret-of-this-test"
SETTINGS = {
    "RECOVERY_OPERATOR_ACCESS_TOKEN": OPERATOR,
    "SHADOW_DIAGNOSIS_ENABLED": "true",
    "PROVIDER_OUTAGE_PAUSE_ENABLED": "true",
    # Only faster.
    "RECOVERY_INCIDENT_RECHECK_DELAY_SECONDS": "15",
    "PAYMENT_LAB_RECOVERY_CLAIM_TIMEOUT_SECONDS": "10",
}
ASKS = "Complete payment"


def sql(url: str, statement: str, *, alone: bool = False, **values: Any) -> list[dict[str, Any]]:
    async def run() -> list[dict[str, Any]]:
        engine = create_async_engine(url, **({"isolation_level": "AUTOCOMMIT"} if alone else {}))
        try:
            async with engine.begin() as connection:
                found = await connection.execute(text(statement), values)
                return [dict(row) for row in found.mappings()] if found.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(run())


@contextmanager
def own_database() -> Iterator[Copy]:
    configured = get_settings().database_url
    if configured is None or not configured.get_secret_value():
        pytest.skip("Database URL is not configured")
    url = make_url(configured.get_secret_value())
    admin, name = url.render_as_string(hide_password=False), f"acceptance_{uuid4().hex}"
    sql(admin, f'CREATE DATABASE "{name}"', alone=True)
    try:
        address = url.set(database=name).render_as_string(hide_password=False)
        yield Copy(create_async_engine(address), address)
    finally:
        sql(admin, f'DROP DATABASE "{name}" WITH (FORCE)', alone=True)


@dataclass
class Bought:
    """One customer of the sample shop."""

    world: "World"
    page: str
    number: int
    order_id: str

    @property
    def text(self) -> str:
        return self.world.all.shop.get(self.page).text

    @property
    def row(self) -> dict[str, Any]:
        (row,) = [r for r in self.world.all.shop_rows("orders") if r["id"] == self.number]
        return row

    @property
    def token(self) -> str:
        return str(self.row["pay_url"]).rsplit("/", 1)[1]

    @property
    def delivered(self) -> list[str]:
        rows = self.world.all.shop_rows("fulfilments")
        return [row["payment_id"] for row in rows if row["order_id"] == self.number]

    def press(self, action: str, **form: str) -> httpx2.Response:
        return self.world.all.shop.post(f"{self.page}/{action}", data=form)

    def pays(self, status: str, *, age: int = 0, tell: bool = True, **more: Any) -> dict[str, Any]:
        """A try at Razorpay, and its notice to ReclaimRail."""
        order_id = more.pop("order_id", self.order_id)
        reason = more.pop("reason", {})
        payment = self.world.all.razorpay.pay(order_id, status, age=age, **more)
        payment |= reason
        if tell:
            self.tell(payment, status, age=age)
        return payment

    def tell(self, payment: dict[str, Any], status: str, *, age: int = 0) -> None:
        notice = self.world.all.razorpay.notice(payment, status, ACCOUNT, WEBHOOK_SECRET, age=age)
        assert self.world.all.notify(notice) in {200, 202}

    def comes_back_from_checkout(self, payment: dict[str, Any]) -> bool:
        signature = signature_of(payment["order_id"], payment["id"])
        answer = self.press("paid", payment_id=payment["id"], signature=signature)
        return bool(answer.json()["paid"])

    def pays_at_the_address(self) -> dict[str, Any]:
        # The page asks Razorpay at most every three seconds. Until then it says so.
        opened = wait_for(
            "an answer of the page",
            lambda: (
                (found := self.world.all.page("open", token=self.token).json())["answer"]
                != "cannot_check"
                and found
            ),
        )
        assert opened["answer"] == "open", opened
        assert opened["checkout"]["order_id"] == self.order_id
        payment = self.pays("captured", tell=False)
        self.world.all.page(
            "report",
            token=self.token,
            razorpay_payment_id=payment["id"],
            razorpay_signature=signature_of(self.order_id, payment["id"]),
        )
        self.tell(payment, "captured")
        return payment

    def rows(self, what: str) -> list[dict[str, Any]]:
        """Records of ReclaimRail about this purchase only."""
        orders = [self.order_id, self.row["razorpay_order_id"]]
        cases = (
            "SELECT c.id FROM recovery_cases c JOIN payment_attempts a "
            "ON a.id = c.payment_attempt_id WHERE a.provider_order_id = ANY(:orders)"
        )
        statement = {
            "cases": f"SELECT * FROM recovery_cases WHERE id IN ({cases})",
            "asked": (
                f"SELECT * FROM recovery_actions WHERE recovery_case_id IN ({cases}) "
                "AND action_type IN ('resume_original_order', 'create_payment_link') "
                "AND status NOT IN ('approval_required', 'cancelled', 'blocked')"
            ),
            "approvals": (
                f"SELECT * FROM recovery_approvals WHERE recovery_case_id IN ({cases}) "
                "ORDER BY requested_at"
            ),
            "credits": f"SELECT * FROM recovery_credits WHERE recovery_case_id IN ({cases})",
            "decisions": (
                f"SELECT * FROM recovery_decisions WHERE recovery_case_id IN ({cases}) "
                "ORDER BY sequence_number DESC"
            ),
            "payments": "SELECT * FROM payment_attempts WHERE provider_order_id = ANY(:orders)",
            "addresses": "SELECT * FROM resume_sessions WHERE provider_order_id = ANY(:orders)",
        }[what]
        return sql(self.world.database, statement, orders=orders)


@dataclass
class World:
    all: Everything
    database: str

    def buys(self, *, contact: bool = True, product: str = "shirt") -> Bought:
        known = {row["id"] for row in self.all.shop_rows("orders")}
        form = {"product": product} | ({"contact": "yes"} if contact else {})
        page = self.all.shop.post("/orders", data=form).headers["Location"]
        (row,) = [r for r in self.all.shop_rows("orders") if r["id"] not in known]
        assert row["reported"] == 1, "ReclaimRail knows the order before anybody can pay it"
        self.all.razorpay.orders[row["razorpay_order_id"]]["created_at"] -= EARLIER
        return Bought(self, page, row["id"], row["razorpay_order_id"])

    def bought_and_failed(self, **more: Any) -> Bought:
        """The payment failed for certain ten minutes ago, and the customer left."""
        customer = self.buys(**{k: more.pop(k) for k in ("contact", "product") if k in more})
        customer.pays("failed", age=EARLIER, **more)
        return customer

    def lets_an_hour_pass(self, customer: Bought) -> None:
        """Only the times of this address are moved. The database normally forbids that."""

        async def run() -> None:
            engine = create_async_engine(self.database)
            async with engine.begin() as connection:
                for statement in (
                    "ALTER TABLE resume_sessions DISABLE TRIGGER USER",
                    "UPDATE resume_sessions SET created_at = created_at - INTERVAL '2 hours', "
                    "expires_at = expires_at - INTERVAL '2 hours' "
                    f"WHERE provider_order_id = '{customer.order_id}'",  # noqa: S608
                    "ALTER TABLE resume_sessions ENABLE TRIGGER USER",
                ):
                    await connection.execute(text(statement))
            await engine.dispose()

        asyncio.run(run())

    def one_whole_round(self) -> None:
        """A later customer gets an address, so everybody before was looked at as well."""
        other = self.bought_and_failed()
        wait_for("the address of a later customer", lambda: ASKS in other.text)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    with (
        own_database() as copy,
        whole_product(copy, tmp_path_factory.mktemp("shop"), **SETTINGS) as everything,
    ):
        yield World(everything, copy.url)


def test_1_a_customer_who_pays_is_left_alone(world: World) -> None:
    normal, second_try = world.buys(), world.buys()
    assert normal.comes_back_from_checkout(normal.pays("captured"))
    # A wrong PIN, and the same customer succeeds at once.
    second_try.pays("failed", age=EARLIER)
    assert second_try.comes_back_from_checkout(second_try.pays("captured"))
    world.one_whole_round()
    for customer in (normal, second_try):
        assert len(customer.delivered) == 1 and "your order is paid" in customer.text
        assert customer.rows("asked") == customer.rows("addresses") == []
        assert customer.rows("credits") == [], "this sale is not ours"


def test_2_a_customer_who_left_is_asked_only_with_consent(world: World) -> None:
    no_consent, left = world.bought_and_failed(contact=False), world.bought_and_failed()
    ignores = world.bought_and_failed()
    for customer in (left, ignores):
        wait_for("the address", lambda customer=customer: ASKS in customer.text)
    assert left.delivered == []
    paid = left.pays_at_the_address()
    wait_for("the delivery", lambda: left.delivered == [paid["id"]])
    wait_for("the credit", lambda: len(left.rows("credits")) == 1)
    assert no_consent.rows("addresses") == [] and ASKS not in no_consent.text
    # The other one never comes. An hour is over: only the times in the database are moved.
    world.lets_an_hour_pass(ignores)
    wait_for("the end", lambda: ignores.rows("addresses")[0]["state"] == "expired")
    assert world.all.page("open", token=ignores.token).json()["answer"] == "expired"
    assert ignores.rows("credits") == ignores.delivered == []


def test_3_a_payment_on_another_order_of_the_purchase_ends_the_request(world: World) -> None:
    customer = world.bought_and_failed()
    wait_for("the address", lambda: ASKS in customer.text)
    token, first_order = customer.token, customer.order_id
    # The customer starts again in the shop. That is a second order at Razorpay.
    assert customer.press("again").status_code == 303
    second_order = customer.row["razorpay_order_id"]
    assert second_order != first_order
    wait_for("the second report", lambda: customer.row["reported"] == 1)
    paid = customer.pays("captured", order_id=second_order)
    assert customer.comes_back_from_checkout(paid)
    wait_for(
        "the closed address",
        lambda: world.all.page("open", token=token).json()["answer"] != "open",
    )
    purchases = wait_for(
        "the paid purchase",
        lambda: sql(
            world.database,
            "SELECT * FROM purchases WHERE paid_provider_payment_id = :payment",
            payment=paid["id"],
        ),
    )
    assert len(purchases) == 1 and customer.delivered == [paid["id"]]
    assert len(customer.rows("addresses")) == 1 and customer.rows("credits") == []


def test_4_what_is_not_clear_is_never_guessed(world: World) -> None:
    waiting, timeout, refunded, twice = (world.buys() for _ in range(4))
    waiting.pays("failed", age=EARLIER)
    waiting.pays("authorized")
    timeout.pays(
        "failed",
        age=EARLIER,
        reason={"error_code": "GATEWAY_ERROR", "error_reason": "payment_timed_out"},
        tell=False,
    )
    (payment,) = [
        p for p in world.all.razorpay.payments.values() if p["order_id"] == timeout.order_id
    ]
    timeout.tell(payment, "failed", age=EARLIER)
    paid = refunded.pays("captured")
    refunded.tell(world.all.razorpay.refund(paid["id"]), "refunded")
    twice.press("again")
    both = [
        twice.pays("captured", order_id=o) for o in (twice.order_id, twice.row["razorpay_order_id"])
    ]
    twice.comes_back_from_checkout(both[1])
    world.one_whole_round()

    for customer in (waiting, timeout, refunded, twice):
        assert customer.rows("asked") == [] and ASKS not in customer.text
    assert timeout.delivered == waiting.delivered == []
    # Two payments: the shop delivers nothing by itself, and both sides keep it for a person.
    assert twice.delivered == [] and twice.row["needs_person"] == "paid_twice"
    doubled = wait_for(
        "the noticed double payment",
        lambda: sql(
            world.database,
            "SELECT * FROM purchases WHERE possible_double_payment_at IS NOT NULL",
        ),
    )
    ids = {payment["id"] for payment in both}
    assert {doubled[0]["paid_provider_payment_id"], doubled[0]["possible_double_payment_id"]} == ids


def test_5_an_outage_pauses_only_the_customers_it_touches(world: World) -> None:
    begun, bank = int(time.time()) - EARLIER - 60, {"method": "netbanking", "bank": "HDFC"}

    def outage(status: str) -> None:
        notice = world.all.razorpay.downtime_notice(status, ACCOUNT, WEBHOOK_SECRET, begun=begun)
        assert world.all.notify(notice) in {200, 202}

    outage("started")
    wait_for("the outage", lambda: sql(world.database, "SELECT id FROM provider_downtimes"))
    touched, other = world.bought_and_failed(**bank), world.bought_and_failed()
    wait_for("the address of the other customer", lambda: ASKS in other.text)
    wait_for(
        "the pause",
        lambda: [d for d in touched.rows("decisions") if d["intervention"] == "pause_recovery"],
    )
    assert touched.rows("addresses") == []
    outage("resolved")
    wait_for("the address after the outage", lambda: ASKS in touched.text, 120)
    # That many waiting customers start in growing steps: test_outage_resumption_integration.py.


def test_6_a_message_of_the_customer_stops_or_holds_and_is_no_proof(world: World) -> None:
    said = {
        "stop": "Please do not message me again",
        "claim": "Maine payment kar diya hai, paise kat gaye",
        "unclear": "bhai wo wala scene kya hua, dekh lo na",
    }
    customers = {name: world.buys() for name in said}
    for name, customer in customers.items():
        assert customer.press("message", text=said[name]).status_code == 303

    def heard() -> bool:
        rows = world.all.shop_rows("reports")
        found = [r["confirmed_with"] for r in rows if r["path"] == "/merchant/customer-messages"]
        return len(found) == 3 and set(found) <= {200, 202}

    # A purchase that ReclaimRail does not know yet is a "later" to the shop, and it sends again.
    wait_for("the confirmed messages", heard)
    for customer in customers.values():
        customer.pays("failed", age=EARLIER)
    stored = sql(world.database, "SELECT * FROM customer_messages ORDER BY received_at")
    assert [row["contact_stopped"] for row in stored] == [True, False, False]
    world.one_whole_round()
    for customer in customers.values():
        assert ASKS not in customer.text and customer.rows("addresses") == []
        assert customer.delivered == [], "a sentence is no payment"
    assert not any(p["current_state"] == "captured" for p in customers["claim"].rows("payments"))


def test_7_every_end_of_the_request_is_told_once(world: World) -> None:
    fails, ignores = world.bought_and_failed(), world.bought_and_failed()
    for customer in (fails, ignores):
        wait_for("the address", lambda customer=customer: ASKS in customer.text)
    # The next try at the address fails as well. The same address stays, and nobody is asked twice.
    world.all.page("open", token=fails.token)
    fails.pays("failed")
    paid = fails.pays_at_the_address()
    wait_for("the delivery", lambda: fails.delivered == [paid["id"]])
    wait_for("the credit", lambda: len(fails.rows("credits")) == 1)
    assert fails.pays("captured", payment_id=paid["id"]) and len(fails.rows("credits")) == 1
    world.lets_an_hour_pass(ignores)
    wait_for("the end", lambda: ignores.rows("addresses")[0]["state"] == "expired")
    assert world.all.page("open", token=ignores.token).json()["checkout"] is None
    world.one_whole_round()
    for customer in (fails, ignores):
        assert len(customer.rows("addresses")) == len(customer.rows("asked")) == 1
    # Payment Links and their reminders: test_recovery_reminder_integration.py.


def test_8_trouble_stale_answers_and_a_cancelled_order(world: World) -> None:
    # A large amount needs a person. While it waits, the customer pays after all.
    large = world.bought_and_failed(product="saree")
    (approval,) = wait_for("the question", lambda: large.rows("approvals"))
    late = large.pays("captured")
    for status in ("captured", "authorized"):
        large.tell(late, status)
    wait_for(
        "the stored payment",
        lambda: any(p["current_state"] == "captured" for p in large.rows("payments")),
    )
    decided = httpx2.post(
        f"{world.all.url('api')}/recovery/approvals/{approval['id']}/decision",
        headers={"X-ReclaimRail-Operator-Token": OPERATOR},
        json={
            "decision": "approve",
            "reviewer_id": "asha",
            "reason": "Looks fine",
            "expected_version": approval["version"],
        },
        trust_env=False,
    )
    # Too late, either because the payment ended the question or because the check found it.
    assert decided.status_code in {200, 409}, decided.text
    assert {row["status"] for row in large.rows("approvals")} == {"invalidated"}
    assert large.rows("asked") == large.rows("addresses") == []

    # Razorpay says "too many requests". The product rests for a minute before it asks again.
    whole, refused = world.all.razorpay.answer, list[str]()

    def busy(method: str, path: str, sent: Any) -> tuple[int, Any]:
        if not refused and method == "GET":
            refused.append(path)
            return 429, {"error": {"code": "BAD_REQUEST_ERROR", "description": "Too many requests"}}
        return whole(method, path, sent)

    world.all.razorpay.answer = busy  # type: ignore[method-assign]
    try:
        slow = world.bought_and_failed()
        # A worker dies in the middle.
        world.all.processes.kill("payment-lab-recovery")
        world.all.processes.start("payment-lab-recovery")
        wait_for("the address in spite of it", lambda: ASKS in slow.text, 180)
    finally:
        world.all.razorpay.answer = whole  # type: ignore[method-assign]
    assert len(refused) == 1 and len(slow.rows("addresses")) == 1

    # The customer cancels. The shop never delivers it, whatever arrives later.
    assert slow.press("cancel").status_code == 303
    paid = slow.pays("captured")
    assert slow.comes_back_from_checkout(paid) is False
    assert slow.delivered == [] and slow.row["needs_person"] == "paid_and_cancelled"
    wait_for(
        "the stored payment",
        lambda: [p for p in slow.rows("payments") if p["current_state"] == "captured"],
    )
    # A4: this product has no entry for the report yet, so it waits in the shop ...
    (report,) = [r for r in world.all.shop_rows("reports") if r["path"] == PATH]
    assert report["confirmed_with"] is None and report["tries"] >= 1
    # ... and the entry A4 will build reads exactly these bytes and stops the purchase.
    store = PurchaseReportsInMemory()
    asyncio.run(the_entry_stops_it(store, report["body"].encode(), slow))


async def the_entry_stops_it(store: PurchaseReportsInMemory, body: bytes, customer: Bought) -> None:
    stamp = str(int(time.time()))
    headers = {
        "X-ReclaimRail-Account": ACCOUNT,
        "X-ReclaimRail-Timestamp": stamp,
        "X-ReclaimRail-Signature": message_signature(
            SHARED, account_id=ACCOUNT, timestamp=stamp, body=body
        ),
    }
    client = TestClient(entry(store, account_id=ACCOUNT, secret=SHARED))
    assert client.post(PATH, content=body, headers=headers).status_code == 202
    assert client.post(PATH, content=body, headers=headers).status_code == 200
    number = json.loads(body)["purchase_number"]
    found = await load_standing(store, PurchaseKey(ACCOUNT, number))
    amount = customer.row["amount_minor"]
    assert why_not_to_ask(found, amount_minor=amount, currency="INR") is StopReason.CANCELLED
