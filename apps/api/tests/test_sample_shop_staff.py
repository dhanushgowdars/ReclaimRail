"""The page of the shop's staff: what needs a person, and what nobody confirmed (AR-12, EFF-09).

Razorpay and ReclaimRail are stand-ins on this computer. Nothing here delivers or gives money back.
"""

import re
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx2
import pytest

from tests.simulated_razorpay import Razorpay, signature_of, signed
from tests.test_sample_shop import (
    ACCOUNT,
    EVENTS,
    STATUS,
    Listener,
    config,
    listener,
    message,
    offers_payment,
    page_of,
    rows,
    send,
    shop_module,
)

__all__ = ["listener"]
PASSWORD = "the-staff-of-this-shop"
NOTHING = {"credit": None, "payment_id": None}


class WithRefunds(Razorpay):
    """The stand-in, and beside it the list of refunds of one payment as Razorpay documents it."""

    def __init__(self) -> None:
        super().__init__()
        self.refunds: dict[str, dict[str, Any]] = {}

    def back(self, payment: dict[str, Any], status: str, name: str = "rfnd_1") -> None:
        amount = payment["amount"]
        self.refunds[name] = {"payment_id": payment["id"], "amount": amount, "status": status}
        done = status == "processed"
        payment |= {"status": "refunded" if done else "captured"}
        payment["amount_refunded"] = amount if done else 0

    def answer(self, method: str, path: str, sent: Any) -> tuple[int, Any]:
        if match := re.fullmatch(r"/v1/payments/(\w+)/refunds", path):
            found = [item for item in self.refunds.values() if item["payment_id"] == match[1]]
            return 200, {"entity": "collection", "count": len(found), "items": found}
        return super().answer(method, path, sent)


@pytest.fixture
def razorpay(monkeypatch: pytest.MonkeyPatch) -> Iterator[WithRefunds]:
    found = WithRefunds()
    server = found.serve()
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    monkeypatch.setattr(shop_module, "RAZORPAY", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setattr(shop_module, "WRONG_PASSWORD_SECONDS", 0)
    yield found
    server.shutdown()
    server.server_close()


@pytest.fixture
def shop(tmp_path: Path, razorpay: WithRefunds, listener: Listener) -> Any:
    return shop_module.Shop(
        config(
            tmp_path,
            reclaimrail_url=listener.address,
            webhook_secret=EVENTS,
            staff_password=PASSWORD,
        )
    )


@pytest.fixture
def staff(shop: Any) -> Iterator[httpx2.Client]:
    handler = type("OneShop", (shop_module.Handler,), {"shop": shop})
    server = shop_module.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    with httpx2.Client(
        base_url=f"http://127.0.0.1:{server.server_address[1]}",
        auth=("asha", PASSWORD),
        trust_env=False,
    ) as client:
        yield client
    server.shutdown()
    server.server_close()


def token(staff: httpx2.Client, path: str = "/staff") -> str:
    found = re.search(r'name="token" value="(\w+)"', staff.get(path).text)
    assert found is not None
    return found[1]


def settle(staff: httpx2.Client, order: Any, outcome: str, **changes: str) -> httpx2.Response:
    """As a person does it: open the page, choose, write a note and send."""
    path = f"/staff/orders/{order['id']}"
    page = staff.get(path).text
    hidden = dict(re.findall(r'name="(token|seen)" value="(\w+)"', page))
    form = hidden | {"outcome": outcome, "note": "Looked at the Dashboard"} | changes
    return staff.post(f"{path}/settle", data=form)


def twice_paid(shop: Any, razorpay: WithRefunds) -> tuple[Any, list[dict[str, Any]]]:
    order = shop.buy(may_be_contacted=True)
    newer = shop.order_again(order["page_key"])
    both = [razorpay.pay(o["razorpay_order_id"], "captured") for o in (order, newer)]
    shop.razorpay_event(*razorpay.notice(both[0], "captured", ACCOUNT, EVENTS))
    current = shop.order(order["page_key"])
    assert current["needs_person"] == "paid_twice"
    return current, both


def cancelled_and_paid(shop: Any, razorpay: WithRefunds) -> tuple[Any, dict[str, Any]]:
    order = shop.buy(may_be_contacted=True)
    assert shop.end(order["page_key"]) is True
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    shop.razorpay_event(*razorpay.notice(paid, "captured", ACCOUNT, EVENTS))
    current = shop.order(order["page_key"])
    assert current["needs_person"] == "paid_and_cancelled"
    return current, paid


# --- Who gets in. ------------------------------------------------------------------------------


def test_the_page_needs_the_password_and_a_name(shop: Any, staff: httpx2.Client) -> None:
    assert staff.get("/staff").status_code == 200
    for wrong in (None, ("asha", "wrong"), ("", PASSWORD), ("asha", ""), ("a\nb", PASSWORD)):
        for path in ("/staff", "/staff/orders/1", "/staff/nothing"):
            answer = httpx2.get(f"{staff.base_url}{path}", auth=wrong, trust_env=False)
            assert answer.status_code == 401 and "Basic" in answer.headers["WWW-Authenticate"]
            assert "Needs a person" not in answer.text
        post = httpx2.post(f"{staff.base_url}/staff/reports/1/send", auth=wrong, trust_env=False)
        assert post.status_code == 401


def test_without_a_password_there_is_no_page(tmp_path: Path, staff: httpx2.Client) -> None:
    shop_module_config = config(tmp_path)
    assert shop_module_config.staff_password == "" and PASSWORD not in repr(shop_module_config)


@pytest.mark.parametrize("password", ["short", "k" * 32])
def test_a_short_password_or_one_of_another_secret_is_refused(
    tmp_path: Path, password: str
) -> None:
    with pytest.raises(ValueError, match="password of the staff page") as problem:
        config(tmp_path, staff_password=password)
    assert password not in str(problem.value)


def test_a_closed_page_answers_nothing(shop: Any, staff: httpx2.Client, tmp_path: Path) -> None:
    shop.config = config(tmp_path)
    for answer in (staff.get("/staff"), staff.post("/staff/reports/1/send", data={"token": ""})):
        assert answer.status_code == 404


def test_another_website_can_change_nothing(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    """The browser would send the password with it. The word in the form it cannot know."""
    order, _ = cancelled_and_paid(shop, razorpay)
    for bad in ("", "0" * 64):
        answer = settle(staff, order, "by_hand", token=bad)
        assert answer.status_code == 403
    assert rows(shop, "settlements") == []
    headers = staff.get(f"/staff/orders/{order['id']}").headers
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store"


# --- What it shows. ----------------------------------------------------------------------------


@pytest.mark.parametrize("reason", sorted(shop_module.PROBLEMS))
def test_every_reason_has_words_and_advice(shop: Any, staff: httpx2.Client, reason: str) -> None:
    order = shop.buy(may_be_contacted=True)
    with shop._write() as db:
        shop._warn(db, order["id"], reason)
    words, advice = shop_module.PROBLEMS[reason]
    assert words in staff.get("/staff").text
    page = staff.get(f"/staff/orders/{order['id']}").text
    assert words in page and advice in page


def test_every_reason_that_can_reach_the_shop_is_known() -> None:
    from app.domain.recovery.shop_messages import Reason

    stopped_only = {
        "customer_stopped",
        "no_confirmed_payment",
        "ended_by_person",
    }
    assert {reason.value for reason in Reason} - stopped_only <= set(shop_module.PROBLEMS)
    assert set(shop_module.PROBLEMS) >= shop_module.OWN_FINDINGS


def test_what_others_wrote_is_shown_as_text(shop: Any, staff: httpx2.Client) -> None:
    order = shop.buy(may_be_contacted=True)
    evil = "<script>alert(1)</script>"
    said = message(order, 1, result="needs_attention", reason=evil, **NOTHING)
    send(shop, said)
    settle(staff, order, "by_hand", note=evil + " and a note")
    for path in ("/staff", f"/staff/orders/{order['id']}"):
        page = staff.get(path).text
        assert "<script" not in page and "&lt;script&gt;" in page


def test_opening_the_page_changes_nothing(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    """Also when Razorpay shows exactly one good payment that the shop could deliver for."""
    order = shop.buy(may_be_contacted=True)
    razorpay.pay(order["razorpay_order_id"], "captured")
    send(shop, message(order, 1, result="needs_attention", reason="other", **NOTHING))
    before = {name: rows(shop, name) for name in ("orders", "fulfilments", "reports")}
    page = staff.get(f"/staff/orders/{order['id']}").text
    assert "captured" in page and "Keep this decision" in page
    staff.get("/staff")
    assert before == {name: rows(shop, name) for name in before}
    assert before["fulfilments"] == []


def test_without_razorpay_nothing_can_be_settled(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds, monkeypatch: pytest.MonkeyPatch
) -> None:
    order, _ = cancelled_and_paid(shop, razorpay)
    page = staff.get(f"/staff/orders/{order['id']}").text
    hidden = dict(re.findall(r'name="(token|seen)" value="(\w+)"', page))
    monkeypatch.setattr(shop_module, "RAZORPAY", "http://127.0.0.1:9")
    silent = staff.get(f"/staff/orders/{order['id']}").text
    assert "Razorpay does not answer" in silent and "Keep this decision" not in silent
    form = hidden | {"outcome": "by_hand", "note": "Handed over by hand"}
    answer = staff.post(f"/staff/orders/{order['id']}/settle", data=form)
    assert answer.status_code == 503 and rows(shop, "settlements") == []


# --- Settling. ---------------------------------------------------------------------------------


def test_a_late_payment_is_settled_only_when_the_money_really_went_back(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order, paid = cancelled_and_paid(shop, razorpay)
    # Kept, only started, failed: each time the money is still with the shop.
    for status in (None, "pending", "failed"):
        if status is not None:
            razorpay.back(paid, status)
        answer = settle(staff, order, "money_returned")
        assert answer.status_code == 409 and "no payment that was given back" in answer.text
    assert "refund failed, still with us" in staff.get(f"/staff/orders/{order['id']}").text
    razorpay.back(paid, "processed")
    word = token(staff, f"/staff/orders/{order['id']}")
    assert settle(staff, order, "money_returned").status_code == 303
    (kept,) = rows(shop, "settlements")
    assert (kept["problem"], kept["outcome"], kept["decided_by"]) == (
        "paid_and_cancelled",
        "money_returned",
        "asha",
    )
    assert shop.order(order["page_key"])["needs_person"] is None
    assert rows(shop, "fulfilments") == [] and len(rows(shop, "reports")) == 1
    assert "This order is closed" in page_of(shop, order["page_key"])
    # Once only.
    assert settle(staff, order, "by_hand", token=word).status_code == 409
    assert len(rows(shop, "settlements")) == 1


def test_one_of_two_payments_back_is_not_a_delivery(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order, both = twice_paid(shop, razorpay)
    razorpay.back(both[1], "processed")
    # One is kept and nothing was delivered. That needs a hand, not a click that says "all back".
    answer = settle(staff, order, "money_returned")
    assert answer.status_code == 409 and "still with us" in answer.text
    assert settle(staff, order, "no_payment").status_code == 409, "there was one"
    assert settle(staff, order, "by_hand").status_code == 303
    assert rows(shop, "fulfilments") == [] and rows(shop, "reports") == []
    for _ in range(2):
        shop.razorpay_event(*razorpay.notice(both[0], "captured", ACCOUNT, EVENTS))
        shop.look_again(order["page_key"])
    # ReclaimRail now sees one good payment. The person has handed it over already.
    send(shop, message(order, 1, payment_id=both[0]["id"]))
    now = shop.order(order["page_key"])
    assert rows(shop, "fulfilments") == [] and now["needs_person"] is None
    assert not offers_payment_or_change(shop, order)


def offers_payment_or_change(shop: Any, order: Any) -> bool:
    page = page_of(shop, order["page_key"])
    changed = shop.end(order["page_key"])
    again = shop.order_again(order["page_key"])
    return (
        'id="pay"' in page
        or "Complete payment" in page
        or changed
        or again["razorpay_order_id"] != order["razorpay_order_id"]
    )


def test_all_money_back_ends_the_purchase_and_reclaimrail_hears_it(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds, listener: Listener
) -> None:
    order, both = twice_paid(shop, razorpay)
    for number, paid in enumerate(both):
        razorpay.back(paid, "processed", f"rfnd_{number}")
    assert settle(staff, order, "money_returned").status_code == 303
    assert b'"cancelled"' in listener.bodies(STATUS)[0]
    assert shop.order(order["page_key"])["ended"] == "cancelled"
    assert not offers_payment_or_change(shop, order)


def test_a_refund_that_fails_afterwards_comes_back_to_the_staff(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    """A4.1: the corrected result has a higher sequence, and Razorpay's own event says it too."""
    order = shop.buy(may_be_contacted=True)
    newer = shop.order_again(order["page_key"])
    first = razorpay.pay(order["razorpay_order_id"], "captured")
    shop.razorpay_event(*razorpay.notice(first, "captured", ACCOUNT, EVENTS))
    second = razorpay.pay(newer["razorpay_order_id"], "captured")
    double = {"result": "needs_attention", "reason": "possible_double_payment", **NOTHING}
    send(shop, message(newer, 1, **double))
    razorpay.back(second, "processed")
    assert settle(staff, order, "money_returned").status_code == 303
    assert shop.order(order["page_key"])["needs_person"] is None

    razorpay.back(second, "failed")
    send(shop, message(newer, 3, **double))
    # An older word that comes late does not take the warning away.
    send(shop, message(newer, 2, payment_id=first["id"]))
    assert shop.order(order["page_key"])["needs_person"] == "possible_double_payment"
    assert settle(staff, order, "money_returned").status_code == 409
    page = staff.get(f"/staff/orders/{order['id']}").text
    assert "Decided before" in page and "refund failed, still with us" in page
    # The second try works. A newer result without a problem takes the warning away by itself.
    razorpay.back(second, "processed", "rfnd_2")
    send(shop, message(newer, 4, payment_id=first["id"]))
    assert shop.order(order["page_key"])["needs_person"] is None
    assert [row["payment_id"] for row in rows(shop, "fulfilments")] == [first["id"]]
    assert len(rows(shop, "settlements")) == 1


def refund_event(payment: dict[str, Any], name: str) -> tuple[dict[str, str], bytes]:
    refund = {"id": name, "payment_id": payment["id"], "amount": payment["amount"]}
    return signed("refund", "failed", refund, ACCOUNT, EVENTS, payment=payment)


def test_razorpays_own_event_about_a_failed_refund_is_told_once(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order, paid = cancelled_and_paid(shop, razorpay)
    razorpay.back(paid, "processed")
    settle(staff, order, "money_returned")
    razorpay.back(paid, "failed")
    event = refund_event(paid, "rfnd_1")
    shop.razorpay_event(*event)
    assert shop.order(order["page_key"])["needs_person"] == "refund_failed"
    assert settle(staff, order, "money_returned").status_code == 409
    razorpay.back(paid, "processed", "rfnd_2")
    assert settle(staff, order, "money_returned").status_code == 303
    shop.razorpay_event(*event)
    assert shop.order(order["page_key"])["needs_person"] is None, "the same event again"
    # An event that contradicts itself, one about another order, and a forged one.
    shop.razorpay_event(*refund_event(paid | {"order_id": "order_other"}, "rfnd_3"))
    with pytest.raises(shop_module.NotGenuine):
        shop.razorpay_event({**event[0], "X-Razorpay-Signature": "0" * 64}, event[1])
    assert shop.order(order["page_key"])["needs_person"] is None
    assert len(rows(shop, "settlements")) == 2


def test_a_payment_that_the_person_did_not_see_is_never_delivered(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order = shop.buy(may_be_contacted=True)
    send(shop, message(order, 1, result="needs_attention", reason="dispute", **NOTHING))
    assert settle(staff, order, "by_hand").status_code == 303
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    signature = signature_of(order["razorpay_order_id"], paid["id"])
    assert shop.paid_in_checkout(order["page_key"], paid["id"], signature) is False
    assert shop.order(order["page_key"])["needs_person"] == "paid_after_closing"
    send(shop, message(order, 2, payment_id=paid["id"]))
    assert rows(shop, "fulfilments") == []


def test_a_captured_event_is_not_lost_when_razorpay_shows_it_later(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order = shop.buy(may_be_contacted=True)
    send(shop, message(order, 1, result="needs_attention", reason="dispute", **NOTHING))
    settle(staff, order, "by_hand")
    late = razorpay.pay(order["razorpay_order_id"], "authorized")
    event = razorpay.notice(late, "captured", ACCOUNT, EVENTS)
    with pytest.raises(shop_module.NotPossible):
        shop.razorpay_event(*event)
    razorpay.pay(order["razorpay_order_id"], "captured", payment_id=late["id"])
    shop.razorpay_event(*event)
    assert shop.order(order["page_key"])["needs_person"] == "paid_after_closing"


def test_an_order_without_a_payment_is_closed_and_never_offered_again(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds, listener: Listener
) -> None:
    """The money that ReclaimRail saw may stand on a link that the shop cannot see. So a person can
    end the order here, but nobody can open it for another payment."""
    order = shop.buy(may_be_contacted=True)
    razorpay.pay(order["razorpay_order_id"], "failed")
    send(shop, message(order, 1, result="needs_attention", reason="dispute", **NOTHING))
    assert "a link of its own" in staff.get(f"/staff/orders/{order['id']}").text
    waiting = razorpay.pay(order["razorpay_order_id"], "authorized")
    for outcome in ("no_payment", "by_hand"):
        assert "on its way" in settle(staff, order, outcome).text
    razorpay.pay(order["razorpay_order_id"], "failed", payment_id=waiting["id"])
    assert settle(staff, order, "no_payment").status_code == 303
    assert not offers_payment_or_change(shop, order)
    assert b'"cancelled"' in listener.bodies(STATUS)[0]
    late = razorpay.pay(order["razorpay_order_id"], "captured")
    shop.razorpay_event(*razorpay.notice(late, "captured", ACCOUNT, EVENTS))
    assert shop.order(order["page_key"])["needs_person"] == "paid_and_cancelled"
    assert rows(shop, "fulfilments") == []


@pytest.mark.parametrize("what", ["payment", "message", "refund"])
def test_a_decision_counts_only_for_what_the_person_saw(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds, what: str
) -> None:
    order, paid = cancelled_and_paid(shop, razorpay)
    page = staff.get(f"/staff/orders/{order['id']}").text
    hidden = dict(re.findall(r'name="(token|seen)" value="(\w+)"', page))
    if what == "payment":
        razorpay.pay(order["razorpay_order_id"], "captured")
    elif what == "refund":
        razorpay.back(paid, "pending")
    else:
        send(shop, message(order, 1, result="needs_attention", reason="dispute", **NOTHING))
    form = hidden | {"outcome": "by_hand", "note": "Handed over by hand"}
    answer = staff.post(f"/staff/orders/{order['id']}/settle", data=form)
    assert answer.status_code == 409 and "Something changed" in answer.text
    assert rows(shop, "settlements") == []


def test_two_people_at_once_make_one_decision(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order, _ = cancelled_and_paid(shop, razorpay)
    page = staff.get(f"/staff/orders/{order['id']}").text
    hidden = dict(re.findall(r'name="(token|seen)" value="(\w+)"', page))
    form = hidden | {"outcome": "by_hand", "note": "Handed over by hand"}
    codes: list[int] = []

    def press() -> None:
        answer = staff.post(f"/staff/orders/{order['id']}/settle", data=form)
        codes.append(answer.status_code)

    together = [threading.Thread(target=press) for _ in range(4)]
    for each in together:
        each.start()
    for each in together:
        each.join()
    assert sorted(codes) == [303, 409, 409, 409] and len(rows(shop, "settlements")) == 1


@pytest.mark.parametrize("changes", [{"note": "  ok  "}, {"outcome": "deliver"}, {"outcome": ""}])
def test_a_decision_needs_a_known_way_and_a_note(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds, changes: dict[str, str]
) -> None:
    order, _ = cancelled_and_paid(shop, razorpay)
    outcome = changes.pop("outcome", "by_hand")
    assert settle(staff, order, outcome, **changes).status_code == 409
    assert rows(shop, "settlements") == []


def test_a_payment_on_a_link_of_reclaimrail_is_shown(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order = shop.buy(may_be_contacted=True)
    link = razorpay.create_order({"amount": 49_900, "currency": "INR", "receipt": "link"})
    paid = razorpay.pay(link["id"], "captured")
    send(shop, message(order, 1, credit="paid_on_link", payment_id=paid["id"]))
    double = {"result": "needs_attention", "reason": "possible_double_payment", **NOTHING}
    send(shop, message(order, 2, **double))
    assert paid["id"] in staff.get(f"/staff/orders/{order['id']}").text


# --- Several warnings at once. None may hide or take away another one. ---------------------------


def warned(order: Any, number: int, reason: str = "dispute") -> dict[str, Any]:
    return message(order, number, result="needs_attention", reason=reason, **NOTHING)


def paid_on_link(razorpay: WithRefunds) -> dict[str, Any]:
    link = razorpay.create_order({"amount": 49_900, "currency": "INR", "receipt": "link"})
    return razorpay.pay(link["id"], "captured")


def on_the_list(staff: httpx2.Client, title: str = "Needs a person") -> bool:
    return "A-1001" in staff.get("/staff").text.split(f"<h2>{title}</h2>")[1].split("<h2>")[0]


def delivered(shop: Any, razorpay: WithRefunds) -> tuple[Any, Any, dict[str, Any]]:
    """The order, its newer order at Razorpay, and the payment it was delivered for."""
    order = shop.buy(may_be_contacted=True)
    newer = shop.order_again(order["page_key"])
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    shop.razorpay_event(*razorpay.notice(paid, "captured", ACCOUNT, EVENTS))
    assert [row["payment_id"] for row in rows(shop, "fulfilments")] == [paid["id"]]
    return order, newer, paid


def test_the_payment_of_a_message_that_came_late_is_still_a_payment(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order, paid = shop.buy(may_be_contacted=True), paid_on_link(razorpay)
    send(shop, warned(order, 2))
    send(shop, message(order, 1, credit="paid_on_link", payment_id=paid["id"]))
    assert f"{paid['id']}: captured" in staff.get(f"/staff/orders/{order['id']}").text
    assert "Razorpay shows a payment" in settle(staff, order, "no_payment").text


def test_a_failed_refund_outlives_the_warning_that_was_there_before(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    _, newer, paid = delivered(shop, razorpay)
    send(shop, warned(newer, 1))
    razorpay.back(paid, "failed")
    shop.razorpay_event(*refund_event(paid, "rfnd_1"))
    page = staff.get("/staff").text
    assert "disputed a payment" in page and "A refund failed" in page
    send(shop, message(newer, 2, result="stopped", reason="paid_without_us", **NOTHING))
    page = staff.get("/staff").text
    assert "disputed a payment" not in page and "A refund failed" in page


def test_a_refund_that_fails_while_a_person_settles_is_not_lost(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds, monkeypatch: pytest.MonkeyPatch
) -> None:
    order, paid = cancelled_and_paid(shop, razorpay)
    razorpay.back(paid, "processed")
    whole = shop.payments_of
    seen: list[int] = []

    def meanwhile(asked: Any) -> Any:
        found = whole(asked)
        seen.append(1)
        if len(seen) == 2:  # The page was the first one, the decision is the second.
            razorpay.back(paid, "failed")
            shop.razorpay_event(*refund_event(paid, "rfnd_1"))
        return found

    monkeypatch.setattr(shop, "payments_of", meanwhile)
    answer = settle(staff, order, "money_returned")
    assert answer.status_code == 409 and "in this moment" in answer.text
    assert rows(shop, "settlements") == [] and "A refund failed" in staff.get("/staff").text


def test_a_failed_refund_of_a_payment_on_a_link_is_found_by_the_payment(
    shop: Any, razorpay: WithRefunds
) -> None:
    order, paid = shop.buy(may_be_contacted=True), paid_on_link(razorpay)
    send(shop, message(order, 1, credit="paid_on_link", payment_id=paid["id"]))
    razorpay.back(paid, "failed")
    shop.razorpay_event(*refund_event(paid, "rfnd_1"))
    assert shop.order(order["page_key"])["needs_person"] == "refund_failed"


def test_a_second_payment_behind_another_warning_stays(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order, newer, paid = delivered(shop, razorpay)
    send(shop, warned(newer, 1))
    second = razorpay.pay(newer["razorpay_order_id"], "captured")
    shop.razorpay_event(*razorpay.notice(second, "captured", ACCOUNT, EVENTS))
    send(shop, message(newer, 2, payment_id=paid["id"]))
    assert shop.order(order["page_key"])["needs_person"] == "paid_twice"
    assert on_the_list(staff)


@pytest.mark.parametrize("before", ["delivered", "closed", "open"])
def test_a_payment_that_razorpay_did_not_answer_about_is_shown_and_asked_later(
    shop: Any,
    staff: httpx2.Client,
    razorpay: WithRefunds,
    monkeypatch: pytest.MonkeyPatch,
    before: str,
) -> None:
    if before == "delivered":
        order, newer, _ = delivered(shop, razorpay)
    else:
        order = newer = shop.buy(may_be_contacted=True)
    if before == "closed":
        send(shop, warned(order, 1))
        assert settle(staff, order, "by_hand").status_code == 303
    paid = razorpay.pay(newer["razorpay_order_id"], "captured")
    with monkeypatch.context() as silent:
        silent.setattr(shop_module, "RAZORPAY", "http://127.0.0.1:9")
        with pytest.raises(shop_module.NotPossible):
            signature = signature_of(newer["razorpay_order_id"], paid["id"])
            shop.paid_in_checkout(order["page_key"], paid["id"], signature)
        assert on_the_list(staff, "Waits for Razorpay")
        now = time.time()
        shop.ask_about_waiting_payments(now)
        assert shop.order(order["page_key"])["asks"] == 1
    # Not again before the pause is over, and then without anybody opening a page.
    shop.ask_about_waiting_payments(now + 10)
    assert on_the_list(staff, "Waits for Razorpay")
    shop.ask_about_waiting_payments(now + 20)
    assert not on_the_list(staff, "Waits for Razorpay")
    problem = {"delivered": "paid_twice", "closed": "paid_after_closing", "open": None}[before]
    assert shop.order(order["page_key"])["needs_person"] == problem
    assert len(rows(shop, "fulfilments")) == (before != "closed")


def test_razorpay_is_asked_less_and_less_about_a_payment_that_stays_open(
    shop: Any, razorpay: WithRefunds
) -> None:
    order = shop.buy(may_be_contacted=True)
    waiting = razorpay.pay(order["razorpay_order_id"], "authorized")
    signature = signature_of(order["razorpay_order_id"], waiting["id"])
    shop.paid_in_checkout(order["page_key"], waiting["id"], signature)
    before, start = len(razorpay.asked), int(time.time())
    for second in range(0, 24 * 3_600, 15):
        shop.ask_about_waiting_payments(start + second)
    # 15 seconds, doubled each time up to an hour, for one whole day.
    assert len(razorpay.asked) - before <= 35


def test_a_warning_of_reclaimrail_is_shown_beside_an_own_finding(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds
) -> None:
    order, _ = twice_paid(shop, razorpay)
    send(shop, warned(order, 1))
    page = staff.get(f"/staff/orders/{order['id']}").text
    assert "Two payments for one order" in page and "disputed a payment" in page
    assert settle(staff, order, "by_hand").status_code == 303
    assert rows(shop, "settlements")[0]["problem"] == "paid_twice, dispute"


def test_an_own_finding_is_kept_beside_paid_without_us(shop: Any, razorpay: WithRefunds) -> None:
    order = shop.buy(may_be_contacted=True)
    newer = shop.order_again(order["page_key"])
    for each in (order, newer):
        razorpay.pay(each["razorpay_order_id"], "captured")
    send(shop, message(newer, 1, result="stopped", reason="paid_without_us", **NOTHING))
    shop.look_again(order["page_key"])
    send(shop, message(newer, 2, result="stopped", reason="no_confirmed_payment", **NOTHING))
    assert shop.order(order["page_key"])["needs_person"] == "paid_twice"
    assert offers_payment(shop, order["page_key"]) is False


# --- Payments that are only partly back, and what the shop itself decides. ----------------------


def test_a_second_payment_with_a_started_refund_still_needs_a_person(
    shop: Any, razorpay: WithRefunds
) -> None:
    order = shop.buy(may_be_contacted=True)
    newer = shop.order_again(order["page_key"])
    kept = razorpay.pay(order["razorpay_order_id"], "captured")
    partly = razorpay.pay(newer["razorpay_order_id"], "captured")
    partly["amount_refunded"] = 100
    shop.razorpay_event(*razorpay.notice(kept, "captured", ACCOUNT, EVENTS))
    assert rows(shop, "fulfilments") == []
    assert shop.order(order["page_key"])["needs_person"] == "paid_twice"


def test_a_payment_that_reclaimrail_saw_first_is_settled_by_the_shop_itself(
    shop: Any, razorpay: WithRefunds
) -> None:
    order = shop.buy(may_be_contacted=True)
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    send(shop, message(order, 1, result="stopped", reason="paid_without_us", **NOTHING))
    assert shop.look_again(order["page_key"]) is True
    assert shop.order(order["page_key"])["needs_person"] is None
    assert [row["payment_id"] for row in rows(shop, "fulfilments")] == [paid["id"]]
    assert "second payment" not in page_of(shop, order["page_key"])


@pytest.mark.parametrize("replaced", [False, True])
def test_paid_without_us_is_no_news_after_the_delivery(
    shop: Any, razorpay: WithRefunds, replaced: bool
) -> None:
    order = shop.buy(may_be_contacted=True)
    if replaced:
        # ReclaimRail speaks about the first order. The customer has a newer one.
        shop.order_again(order["page_key"])
    paid = razorpay.pay(order["razorpay_order_id"], "captured")
    shop.razorpay_event(*razorpay.notice(paid, "captured", ACCOUNT, EVENTS))
    double = {"result": "needs_attention", "reason": "possible_double_payment", **NOTHING}
    send(shop, message(order, 1, **double))
    send(shop, message(order, 2, result="stopped", reason="paid_without_us", **NOTHING))
    assert shop.order(order["page_key"])["needs_person"] is None
    assert "second payment" not in page_of(shop, order["page_key"])


@pytest.mark.parametrize("person_saw_it", [True, False])
def test_paid_without_us_after_a_person_closed_the_order(
    shop: Any, staff: httpx2.Client, razorpay: WithRefunds, person_saw_it: bool
) -> None:
    order = shop.buy(may_be_contacted=True)
    if person_saw_it:
        razorpay.pay(order["razorpay_order_id"], "captured")
    send(shop, message(order, 1, result="needs_attention", reason="dispute", **NOTHING))
    assert settle(staff, order, "by_hand").status_code == 303
    send(shop, message(order, 2, result="stopped", reason="paid_without_us", **NOTHING))
    expected = None if person_saw_it else "paid_without_us"
    assert shop.order(order["page_key"])["needs_person"] == expected
    assert rows(shop, "fulfilments") == []


# --- Reports. ----------------------------------------------------------------------------------


def test_a_waiting_report_is_sent_again_with_the_same_bytes(
    shop: Any, staff: httpx2.Client, listener: Listener
) -> None:
    order = shop.buy(may_be_contacted=True)
    listener.answers = [503, 500, 200]
    shop.end(order["page_key"])
    page = staff.get("/staff").text
    assert "it was cancelled" in page and "answer 503" in page and "may still act" in page
    word = token(staff)
    for _ in range(3):
        assert staff.post("/staff/reports/1/send", data={"token": word}).status_code == 303
    bodies = listener.bodies(STATUS)
    assert len(bodies) == 3 and len(set(bodies)) == 1, "a confirmed report is not sent again"
    assert bodies[0].decode() == rows(shop, "reports")[0]["body"]
    assert "Send the same report now" not in staff.get("/staff").text


def test_orders_that_nobody_heard_about_are_shown_and_reported(
    shop: Any, staff: httpx2.Client, listener: Listener
) -> None:
    listener.answers = [503, 503]
    order = shop.buy(may_be_contacted=True)
    shop.order_again(order["page_key"])
    page = staff.get("/staff").text
    assert page.count("Report it now") == 2
    staff.post("/staff/orders/1/report", data={"token": token(staff)})
    assert "Report it now" not in staff.get("/staff").text
    sent = listener.bodies("/merchant/orders")
    assert len(sent) == 4 and len(set(sent)) == 2


def test_a_contradiction_that_reclaimrail_kept_stays_visible(
    shop: Any, staff: httpx2.Client, listener: Listener
) -> None:
    listener.answers = [409, 409]
    order = shop.buy(may_be_contacted=True)
    shop.end(order["page_key"])
    page = staff.get("/staff").text.split("Reports that contradict what ReclaimRail knew")[1]
    assert page.count("A-1001") == 2


# --- Older data. --------------------------------------------------------------------------------


def test_a_database_from_before_gets_the_new_columns(tmp_path: Path, razorpay: WithRefunds) -> None:
    file = config(tmp_path).database
    shop = shop_module.Shop(config(tmp_path))
    order = shop.buy(may_be_contacted=True)
    shop.end(order["page_key"])
    shop.buy(may_be_contacted=True)
    with closing(sqlite3.connect(file)) as db:
        for table, column in (
            ("orders", "closed"),
            ("orders", "last_answer"),
            ("replaced_orders", "last_answer"),
            ("reports", "last_answer"),
        ):
            db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        for trigger in ("warning_comes", "warning_goes"):
            db.execute(f"DROP TRIGGER {trigger}")
        db.execute("DROP TABLE warnings")
        db.execute("DROP TABLE settlements")
        # What the old shop had noted, of both kinds.
        db.execute("UPDATE orders SET needs_person = 'paid_and_cancelled' WHERE id = 1")
        db.execute("UPDATE orders SET needs_person = 'dispute' WHERE id = 2")
        db.commit()
    again = shop_module.Shop(config(tmp_path))
    lists = again.staff_lists()
    assert [row["last_answer"] for row in lists["reports"]] == [None]
    assert again.order(order["page_key"])["closed"] is None
    found = [tuple(row) for number in (1, 2) for row in again.warnings(number)]
    assert found == [("shop", "paid_and_cancelled"), ("reclaimrail", "dispute")]
