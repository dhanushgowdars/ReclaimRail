"""Plays seven stories through the running demo and prints what the product itself says about them.

It plays the customer and Razorpay. Each line with "checked" was read from the product, the shop or
the simulated Razorpay and compared. If a story does not end as told, the command ends with 1.
Nothing beside Python is needed, and the same file runs with and without containers.

Usage: python -m demo.play
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

T = TypeVar("T")
MINUTE, DAY = 60, 86_400
# A clear failure: the money did not move. An unclear one: nobody knows (docs/INVARIANTS.md, 30).
WRONG_PIN = {"error_reason": "incorrect_pin"}
NO_MONEY = {"error_reason": "insufficient_funds"}
TIMED_OUT = {
    "error_code": "GATEWAY_ERROR",
    "error_description": "Payment timed out",
    "error_source": "gateway",
    "error_reason": "payment_timed_out",
}
# So close to the end of its 24 hours that this command can wait for it. No clock is moved and no
# setting is changed: this customer simply failed almost a day ago.
NEARLY_A_DAY = DAY - 120
# At the end we wait this long and look at everything again: a step may come late.
LOOK_AGAIN_AFTER = 20
# A question that is asked again and again would be a fault of its own.
MOST_ASKED_AGAIN = 2
# Nobody can tell whether this asks us to stop. Only a person can.
PERHAPS_A_STOP = "Can I stop these messages later if I want?"
# A settled failure is planned after this time. A message of the customer may come before.
SETTLED_AFTER = 60
# All that one play may cause at Razorpay: the ten orders, and the link of the late success.
ORDER, LINK = "POST /v1/orders", "POST /v1/payment_links"
WHOLE_PLAY = [ORDER] * 10 + [LINK]
# In seconds, for each thing we wait for. Only a slow computer needs it.
PATIENCE = 180
OUTCOME = "/merchant/delivery-outcome"
MONEY_STEPS = {"create_payment_link", "resume_original_order", "send_recovery_message"}


class NotAsTold(Exception):
    """A story went another way than it says."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


# Never through a proxy: everything stands on this computer.
_opener = build_opener(NoRedirect(), ProxyHandler({}))


def ask(
    url: str, *, method: str = "GET", sent: bytes | None = None, headers: dict[str, str]
) -> tuple[int, dict[str, str], bytes]:
    request = Request(url, data=sent, method=method, headers=headers)  # noqa: S310
    try:
        with _opener.open(request, timeout=30) as answer:
            return answer.status, dict(answer.headers.items()), answer.read()
    except HTTPError as error:
        return error.code, dict(error.headers.items()), error.read()


def rupees(minor: int) -> str:
    return f"Rs {minor / 100:,.2f}"


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text)


@dataclass
class Demo:
    api: str
    shop: str
    razorpay: str
    web: str | None
    reviewer: str = field(repr=False)
    operator: str = field(repr=False)
    lab: str = field(repr=False)
    shared: str = field(repr=False)
    account: str
    hidden: set[str] = field(default_factory=set, repr=False)
    waiting: "list[Waiting]" = field(default_factory=list, repr=False)
    # How many letters each customer may have at the end of the play.
    letters: "list[tuple[Customer, int]]" = field(default_factory=list, repr=False)

    @classmethod
    def from_environment(cls, names: dict[str, str]) -> "Demo":
        found = cls(
            api=names["DEMO_API_URL"],
            shop=names["DEMO_SHOP_URL"],
            razorpay=names["DEMO_RAZORPAY_URL"],
            web=names.get("DEMO_WEB_URL"),
            reviewer=names["RECLAIMRAIL_REVIEWER_ACCESS_TOKEN"],
            operator=names["RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN"],
            lab=names["RECLAIMRAIL_PAYMENT_LAB_ACCESS_TOKEN"],
            shared=names["SAMPLE_SHOP_SHARED_SECRET"],
            account=names["SAMPLE_SHOP_RAZORPAY_ACCOUNT_ID"],
        )
        words = ("KEY", "SECRET", "TOKEN", "PASSWORD", "CODE")
        found.hidden = {
            value
            for name, value in names.items()
            if name.startswith(("RECLAIMRAIL_", "SAMPLE_SHOP_"))
            and name.rsplit("_", 1)[-1] in words
            and value
        } | {found.shared}
        return found

    # --- Printing. ---

    def say(self, text: str = "") -> None:
        """Every line says that nothing here is real, and no line carries a secret."""
        if any(secret in text for secret in self.hidden):
            raise NotAsTold("a line would have shown a secret, so it was not printed")
        print(f"SIMULATED | {text}".rstrip(), flush=True)

    def checked(self, right: bool, what: str) -> None:
        if not right:
            raise NotAsTold(what)
        self.say(f"  checked: {what}")

    def keep_trace(
        self, name: str, customer: "Customer", case_id: str | None, said_in: str | None = None
    ) -> None:
        """One file for each scenario, when DEMO_TRACE_FOLDER is set. Without any secret."""
        folder = os.environ.get("DEMO_TRACE_FOLDER")
        if not folder:
            return
        shown = customer.shown
        case = self.case(case_id) if case_id is not None else None
        trace = {
            "label": "SIMULATED: no real money, bank, Razorpay, customer or mail service",
            "scenario": name,
            "kept_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "purchase": shown["number"],
            "order_id": shown["order"]["razorpay_order_id"],
            "amount_minor": shown["order"]["amount_minor"],
            "letters_in_the_test_inbox": shown["inbox"],
            "what_the_shop_did_with_each_message": [
                {name: row[name] for name in ("sequence", "state", "reason", "changed_at")}
                for row in shown["letters"]
            ],
            "messages_to_the_shop": [json.loads(row["body"]) for row in shown["messages"]],
            "reports_of_the_shop": [
                {
                    "path": row["path"],
                    "body": json.loads(row["body"]),
                    "answer": row["confirmed_with"],
                }
                for row in shown["reports"]
            ],
            "deliveries": shown["deliveries"],
            "messages_of_the_customer": [
                {
                    "text": item["text"],
                    "sent_at": item["sent_at"],
                    "what_the_rules_read": [
                        {name: claim[name] for name in ("kind", "certainty", "verdict", "reason")}
                        for claim in item["claims"]
                    ],
                    "contact_stopped": item["contact_stopped"],
                    "payment_checked_again": item["payment_check_requested"],
                    "a_person_reads_it_because": item["review_reasons"],
                }
                for item in (self.messages(said_in or case_id) if case_id else [])
            ],
            "questions_to_a_person": [
                {name: item[name] for name in ("status", "requested_at", "decided_at")}
                for item in (case["approvals"] if case else [])
            ],
            "case": case
            and {
                "id": case_id,
                "status": case["recovery_case"]["status"],
                "closed_because": case["recovery_case"]["close_reason"],
                "history": [
                    {"at": event["occurred_at"], "what": event["event_type"]}
                    for event in case["audit_chain"]["events"]
                ],
                "credits": [item["amount_minor"] for item in self.ledger("recovered", case_id)],
                "receipts": [
                    {"kind": item["kind"], "sha256": item["document_sha256"]}
                    for item in self.read("/recovery/dashboard/receipts", recovery_case_id=case_id)[
                        "receipts"
                    ]
                ],
            },
        }
        text = json.dumps(trace, ensure_ascii=False, indent=1)
        text = re.sub(r"/r/[A-Za-z0-9_-]{43}", "/r/[secret]", text)
        for secret in self.hidden:
            text = text.replace(secret, "[secret]")
        Path(folder, f"{name}.json").write_text(text + "\n", encoding="utf-8")

    # --- The product, read and used as its people do. ---

    def read(self, path: str, **parameters: str) -> Any:
        headers = {
            "X-ReclaimRail-Reviewer-Token": self.reviewer,
            "X-ReclaimRail-Operator-Token": self.operator,
            "X-ReclaimRail-Lab-Token": self.lab,
        }
        status, _, body = ask(f"{self.api}{path}?{urlencode(parameters)}", headers=headers)
        if status != 200:
            raise NotAsTold(f"the product answers {status} to {path}")
        return json.loads(body)

    def send(self, url: str, sent: Any, **headers: str) -> Any:
        status, _, body = ask(
            url,
            method="POST",
            sent=json.dumps(sent).encode(),
            headers={"Content-Type": "application/json", **headers},
        )
        if status not in {200, 201, 204}:
            raise NotAsTold(f"{urlsplit(url).path} answers {status}")
        return json.loads(body) if body else None

    def says_yes(self, asked: dict[str, Any]) -> bool:
        """A person approves. False: the question had just ended, because the evidence changed."""
        status, _, _ = ask(
            f"{self.api}/recovery/approvals/{asked['approval_id']}/decision",
            method="POST",
            sent=json.dumps(
                {
                    "decision": "approve",
                    "reviewer_id": "demo-operator",
                    "reason": "Checked at the simulated Razorpay: no money arrived",
                    "expected_version": asked["version"],
                }
            ).encode(),
            headers={
                "Content-Type": "application/json",
                "X-ReclaimRail-Operator-Token": self.operator,
            },
        )
        if status not in {200, 409}:
            raise NotAsTold(f"the product answers {status} to a decision")
        return status == 200

    def messages(self, case_id: str) -> list[dict[str, Any]]:
        """What a customer wrote about this case, with what the product made of it."""
        found: list[dict[str, Any]] = self.read(
            "/recovery/customer-messages", recovery_case_id=case_id, open_only="false"
        )["messages"]
        return found

    def of_razorpay(self) -> dict[str, Any]:
        found: dict[str, Any] = json.loads(ask(f"{self.razorpay}/simulate/state", headers={})[2])
        return found

    def money_requests(self) -> list[str]:
        """Links and orders. The end of an older link is no request for money, and may come late."""
        return [each for each in self.of_razorpay()["asked"] if not each.endswith("/cancel")]

    def pays(self, order_id: str, status: str, **how: Any) -> dict[str, Any]:
        found: dict[str, Any] = self.send(
            f"{self.razorpay}/simulate/payments", {"order_id": order_id, "status": status, **how}
        )
        return found

    def ledger(self, entry: str, case_id: str | None = None) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for offset in range(0, 1_000, 100):
            page = self.read(
                "/recovery/dashboard/ledger", entry=entry, limit="100", offset=str(offset)
            )["items"]
            found += [item for item in page if case_id in (None, item["recovery_case_id"])]
            if len(page) < 100:
                return found
        raise NotAsTold("the ledger is too long to be read as a whole")

    def case(self, case_id: str) -> dict[str, Any]:
        found: dict[str, Any] = self.read(f"/recovery/dashboard/cases/{case_id}")
        return found

    def approvals(self, case_id: str, status: str = "pending") -> list[dict[str, Any]]:
        found = self.read("/recovery/approvals", status=status, limit="500")["approvals"]
        return [item for item in found if item["recovery_case_id"] == case_id]

    def genuine(self, message: dict[str, Any]) -> bool:
        """Contracts, section 36: the HMAC over the exact bytes, calculated here once more."""
        name = "X-ReclaimRail-"
        headers = message["headers"]
        text = (
            f"reclaimrail-to-shop.v1.{headers[name + 'Account']}.{headers[name + 'Event']}"
            f".{headers[name + 'Timestamp']}.{message['body']}"
        )
        right = hmac.new(self.shared.encode(), text.encode(), hashlib.sha256).hexdigest()
        return headers[name + "Account"] == self.account and hmac.compare_digest(
            right, headers[name + "Signature"]
        )


def wait_for(what: str, look: Callable[[], T | None], seconds: float = PATIENCE) -> T:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := look():
            return found
        time.sleep(0.5)
    raise NotAsTold(f"after {seconds:.0f} seconds still missing: {what}")


@dataclass
class Customer:
    """Somebody who buys something in the sample shop and agrees to a message about it."""

    demo: Demo
    key: str
    failed_at: int = 0
    # Made up. No number in India begins like this, so it can belong to nobody.
    phone: str = ""

    @classmethod
    def buys(cls, demo: Demo, product: str, phone: str | None = None) -> "Customer":
        status, headers, _ = ask(
            f"{demo.shop}/orders",
            method="POST",
            sent=urlencode({"product": product, "contact": "yes"}).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if status != 303:
            raise NotAsTold(f"the shop answers {status} to a new order")
        found = cls(demo, headers["Location"].rsplit("/", 1)[1])
        found.phone = phone or f"+9100{secrets.randbelow(10**8):08d}"
        demo.hidden |= {found.key, found.phone}
        wait_for("the report of the order", lambda: found.shown["order"]["reported"])
        return found

    def pays(self, status: str, **how: Any) -> dict[str, Any]:
        return self.demo.pays(self.order_id, status, contact=self.phone, **how)

    def presses(self, action: str, **form: str) -> None:
        """A button on a page of the shop."""
        status, _, _ = ask(
            f"{self.demo.shop}/orders/{self.key}/{action}",
            method="POST",
            sent=urlencode(form).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if status != 303:
            raise NotAsTold(f"the shop answers {status} to a customer")

    def letter(self) -> str:
        """The one letter of this customer, read in the test inbox."""
        found = wait_for(f"the letter about {self.number}", lambda: self.shown["inbox"])
        self.has_letters(1)
        token = re.search(r"/r/([A-Za-z0-9_-]{43})", found[0])
        if token is None:
            raise NotAsTold("the letter has no address to pay")
        self.demo.hidden.add(token[1])
        return str(found[0])

    def has_letters(self, number: int) -> None:
        if len(self.shown["inbox"]) != number:
            raise NotAsTold(f"{self.number} has another number of letters than {number}")

    def told(self, outcome: str) -> bool:
        """The shop said once what became of its letter, and the product confirmed it."""
        said = [row for row in self.shown["reports"] if row["path"] == OUTCOME]
        return [(json.loads(row["body"])["outcome"], row["confirmed_with"]) for row in said] == [
            (outcome, 202)
        ]

    @property
    def shown(self) -> dict[str, Any]:
        found: dict[str, Any] = json.loads(
            ask(f"{self.demo.shop}/demo/orders/{self.key}", headers={})[2]
        )
        return found

    @property
    def number(self) -> str:
        return str(self.shown["number"])

    @property
    def order_id(self) -> str:
        return str(self.shown["order"]["razorpay_order_id"])

    @property
    def amount(self) -> int:
        return int(self.shown["order"]["amount_minor"])

    def message(self, kind: str) -> dict[str, Any] | None:
        """The newest message of ReclaimRail of this kind. Its signature is checked here again."""
        for each in reversed(self.shown["messages"]):
            content = json.loads(each["body"])
            if content["type"] == kind:
                if not self.demo.genuine(each):
                    raise NotAsTold("the signature of a message to the shop is wrong")
                return dict(content)
        return None

    def case_id(self) -> str:
        """By the shop's own number, in the list of money that is at risk."""
        mine = f"{self.demo.account}:{self.number}"

        def look() -> str | None:
            for offset in range(0, 1_000, 100):
                page = self.demo.read(
                    "/recovery/dashboard/ledger", entry="at_risk", limit="100", offset=str(offset)
                )["items"]
                for item in page:
                    if item["purchase_reference"] == mine and item["recovery_case_id"]:
                        return str(item["recovery_case_id"])
                if len(page) < 100:
                    break
            return None

        return wait_for(f"the case of {self.number}", look)


@dataclass
class Waiting:
    """A customer whom nobody may ask for money at the end of the play."""

    customer: Customer
    case_id: str
    # The open question to a person. None: still inside the 24 hours, so nobody is asked yet.
    approval_id: str | None


def nothing_was_asked(demo: Demo, customer: Customer, case_id: str, before: list[str]) -> None:
    """Looked at in all three places: the product, the shop and Razorpay."""
    nothing_was_begun(demo, customer, case_id)
    demo.checked(
        demo.money_requests() == before, "the simulated Razorpay was asked for no link and no order"
    )


def nothing_was_begun(demo: Demo, customer: Customer, case_id: str) -> None:
    case = demo.case(case_id)
    begun = [
        action["action_type"]
        for action in case["actions"]
        if action["action_type"] in MONEY_STEPS
        and action["status"] not in {"proposed", "approval_required", "blocked", "cancelled"}
    ]
    demo.checked(
        begun == [] and case["recovery_case"]["active_payment_link_id"] is None,
        "the product began no step that asks for money, and there is no link",
    )
    shown = customer.shown
    demo.checked(
        shown["messages"] == []
        and shown["order"]["pay_url"] is None
        and shown["deliveries"] == []
        and shown["inbox"] == [],
        "the shop got no address to pay, wrote to nobody and delivered nothing",
    )


def question(demo: Demo, case_id: str, seconds: float = PATIENCE) -> dict[str, Any]:
    """The one open question to a person about this case."""
    found = wait_for("the question to a person", lambda: demo.approvals(case_id), seconds)
    if len(found) != 1:
        raise NotAsTold("a person was asked more than once about one case")
    return found[0]


# --- The stories. ---------------------------------------------------------------------------------


@dataclass
class Recovered:
    customer: Customer
    case_id: str


def one_credit(demo: Demo, story: Recovered) -> None:
    amount = story.customer.amount
    credits = demo.ledger("recovered", story.case_id)
    demo.checked(
        [item["amount_minor"] for item in credits] == [amount]
        and demo.ledger("at_risk", story.case_id) == [],
        f"the ledger has exactly one credit for {story.customer.number}: {rupees(amount)}",
    )


def clear_failure(demo: Demo) -> Recovered:
    demo.say("STORY 1 (E1): a clear failure gives one letter and comes back, once")
    customer = Customer.buys(demo, "shirt")
    demo.say(f"  A customer buys {customer.number} for {rupees(customer.amount)}, types a wrong")
    demo.say("  PIN and leaves. Razorpay tells us twice.")
    customer.pays("failed", age=10 * MINUTE, tell=2, reason=WRONG_PIN)
    case_id = customer.case_id()
    letter = customer.letter()
    intent = wait_for("the address in the shop", lambda: customer.message("recovery.intent"))
    # The customer uses what stands in the letter.
    token = re.findall(r"/r/([A-Za-z0-9_-]{43})", letter)[0]
    demo.say(f"  ReclaimRail sends the shop an address: {intent['pay_url'].replace(token, '...')}")
    demo.checked(
        intent["pay_url"] in letter and customer.number in letter,
        "one letter lies in the test inbox, with this address and the number of the order",
    )
    wait_for("the word of the shop about its letter", lambda: customer.told("written"))
    demo.checked(
        "action.pay_address.letter_written" in happened(demo, case_id),
        "the shop said so, signed, and it stands in the history of the case",
    )
    demo.checked(
        intent["order_id"] == customer.order_id and intent["amount_minor"] == customer.amount,
        "its signature is right, and it is for the first order and the same amount",
    )
    opened = demo.send(f"{demo.api}/pay-addresses/open", {"token": token})
    demo.checked(
        opened["answer"] == "open" and opened["checkout"]["order_id"] == customer.order_id,
        "the address opens the first order again, not a second one",
    )
    demo.say("  The customer pays. Razorpay tells us three times.")
    paid = customer.pays("captured", tell=3)
    demo.send(
        f"{demo.api}/pay-addresses/report",
        {
            "token": token,
            "razorpay_payment_id": paid["id"],
            "razorpay_signature": paid["signature"],
        },
    )
    result = wait_for("the result in the shop", lambda: customer.message("purchase.result"))
    demo.say(f"  ReclaimRail tells the shop: {result['result']}, {result['credit']}")
    demo.checked(
        result["result"] == "recovered" and result["payment_id"] == paid["id"],
        "the signature of this result is right (HMAC-SHA256, calculated here again)",
    )
    delivered = customer.shown["deliveries"]
    demo.checked(
        [row["payment_id"] for row in delivered] == [paid["id"]], "the shop delivered once"
    )
    story = Recovered(customer, case_id)
    wait_for("the credit", lambda: demo.ledger("recovered", case_id))
    one_credit(demo, story)
    check_receipt(demo, case_id, result["receipt_sha256"])
    demo.letters.append((customer, 1))
    demo.keep_trace("E1-clear-failure", customer, case_id)
    return story


def happened(demo: Demo, case_id: str) -> list[str]:
    return [event["event_type"] for event in demo.case(case_id)["audit_chain"]["events"]]


def already_paid(demo: Demo) -> Callable[[], None]:
    """Gives back the second look. Until then other customers get their letters."""
    demo.say('STORY 2 (E3): "already paid" holds contact, and proves nothing')
    began = time.monotonic()
    customer = Customer.buys(demo, "shirt")
    demo.say(f"  {customer.number} fails clearly. At once the customer presses 'already paid'.")
    customer.pays("failed", reason=WRONG_PIN)
    customer.presses("already-paid")
    said = wait_for(
        "the message in the product",
        lambda: [row for row in customer.shown["reports"] if row["confirmed_with"] == 202],
    )
    case_id = customer.case_id()
    (message,) = demo.messages(case_id)
    (claim,) = message["claims"]
    demo.say(f"  ReclaimRail reads: {claim['kind']}, {claim['verdict']} ({claim['reason']})")
    demo.checked(
        len(said) == 1 and message["payment_check_requested"] and message["review_reasons"] != [],
        "the payment is checked again at Razorpay, and a person has to read the message",
    )
    demo.say("  We look again after the next two stories, when a letter would long have left.")

    def look_again() -> None:
        demo.say(f'STORY 2 (E3), the second look: {customer.number}, "already paid"')
        time.sleep(max(0, began + SETTLED_AFTER + LOOK_AGAIN_AFTER - time.monotonic()))
        nothing_was_begun(demo, customer, case_id)
        demo.checked(
            demo.ledger("recovered", case_id) == []
            and demo.ledger("at_risk", case_id) != []
            and demo.case(case_id)["payment_lifecycle"]["current_state"] == "failed",
            "nobody calls the order paid: Razorpay shows only the failed payment",
        )
        demo.letters.append((customer, 0))
        demo.keep_trace("E3-already-paid", customer, case_id)

    return look_again


def fails_again(demo: Demo, before: Customer) -> tuple[Customer, str]:
    """The same person buys something else, and that fails clearly too."""
    customer = Customer.buys(demo, "shirt", before.phone)
    customer.pays("failed", age=10 * MINUTE, reason=NO_MONEY)
    return customer, customer.case_id()


def stop(demo: Demo) -> None:
    demo.say('STORY 3 (E4): "stop" ends contact for this customer')
    first = Customer.buys(demo, "shirt")
    first.pays("failed", age=10 * MINUTE, reason=WRONG_PIN)
    case_id = first.case_id()
    if f"/orders/{first.key}/stop" not in first.letter():
        raise NotAsTold("the letter names no way to stop")
    demo.say(f"  {first.number} fails, and one letter leaves. The customer presses 'stop' in it.")
    first.presses("stop")
    wait_for(
        "the stop in the product",
        lambda: any(item["contact_stopped"] for item in demo.messages(case_id)),
    )
    second, later = fails_again(demo, first)
    demo.say(f"  The same customer buys {second.number}. It fails clearly, too.")
    wait_for(
        "the end of the second case, because of the stop",
        lambda: demo.case(later)["recovery_case"]["close_reason"] == "customer_stopped",
    )
    shown = second.shown
    demo.checked(
        shown["messages"] == [] and shown["inbox"] == [] and shown["order"]["pay_url"] is None,
        "nobody writes about it: no word to the shop, no address and no letter",
    )
    demo.letters += [(first, 1), (second, 0)]
    demo.keep_trace("E4-stop", second, later, said_in=case_id)


def harmless(demo: Demo) -> None:
    demo.say("STORY 4 (E4): a message that may be a stop holds a first letter")
    first = Customer.buys(demo, "shirt")
    first.pays("failed", age=10 * MINUTE, reason=WRONG_PIN)
    case_id = first.case_id()
    first.letter()
    demo.checked(True, "another customer, after that stop, still gets the one letter")
    demo.say(f'  About {first.number} the customer writes: "{PERHAPS_A_STOP}"')
    first.presses("message", text=PERHAPS_A_STOP)
    (message,) = wait_for(
        "the message in the product",
        lambda: demo.messages(case_id),
    )
    second, later = fails_again(demo, first)
    demo.say(f"  Nobody has read it. The same customer buys {second.number}, which fails clearly.")
    wait_for(
        "the wait for a person",
        lambda: "action.pay_address.waits_for_message" in happened(demo, later),
    )
    time.sleep(LOOK_AGAIN_AFTER)
    shown = second.shown
    demo.checked(
        shown["messages"] == [] and shown["inbox"] == [],
        "the letter about it waits, and the shop has not even heard of it",
    )
    demo.say("  A person reads the message and finds it harmless.")
    demo.send(
        f"{demo.api}/recovery/customer-messages/{message['message_id']}/resolve",
        {
            "operator_id": "demo-operator",
            "reason": "The customer only asks something",
            "finding": "harmless",
        },
        **{"X-ReclaimRail-Operator-Token": demo.operator},
    )
    second.letter()
    wait_for("the word of the shop about its letter", lambda: second.told("written"))
    demo.checked(True, "everything was checked again, and then one letter left")
    demo.letters += [(first, 1), (second, 1)]
    demo.keep_trace("E4-harmless-message", second, later, said_in=case_id)


def check_receipt(demo: Demo, case_id: str, sha256: str) -> None:
    receipts = demo.read("/recovery/dashboard/receipts", recovery_case_id=case_id)["receipts"]
    (newest,) = [item for item in receipts if item["superseded_at"] is None]
    document = demo.read(f"/recovery/dashboard/receipts/{newest['id']}")["document"]
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    demo.say(f"  The receipt: kind {newest['kind']}, SHA-256 {sha256}")
    demo.checked(
        hashlib.sha256(text.encode()).hexdigest() == sha256 == newest["document_sha256"],
        "the receipt has the hash that the shop was given (calculated here again)",
    )
    answer = demo.read(
        f"/recovery/dashboard/receipts/{newest['id']}/verification", expected_sha256=sha256
    )
    demo.checked(
        answer["integrity"] == "valid" and answer["compared_with_outside_hash"],
        "the product finds the receipt and every record behind it unchanged",
    )


def unclear_failure(demo: Demo, day_ago: Customer) -> None:
    demo.say("STORY 5 (E2): an unclear failure is held for 24 hours, then a person decides")
    customer = Customer.buys(demo, "shirt")
    before = demo.money_requests()
    demo.say(
        f"  A customer buys {customer.number} for {rupees(customer.amount)}. The bank does not"
    )
    demo.say("  answer in time, so nobody knows whether the money has left.")
    customer.pays("failed", age=10 * MINUTE, reason=TIMED_OUT)
    case_id = customer.case_id()
    decision = wait_for("the decision to wait", lambda: held(demo, case_id))
    demo.say(f"  ReclaimRail decides: {decision['intervention']}, because {decision['reasons'][0]}")
    demo.checked(
        decision["policy_answers"]["create_payment_link"]["outcome"] == "block",
        "its rules forbid a link now",
    )
    nothing_was_asked(demo, customer, case_id, before)
    demo.waiting.append(Waiting(customer, case_id, None))

    back = timedelta(seconds=NEARLY_A_DAY)
    dated = f"{back.seconds // 3600} h {back.seconds // 60 % 60} min"
    demo.say(
        f"  {day_ago.number} had the same failure. The demo dated it back by {dated}, so that you"
    )
    demo.say(
        "  can see the end of the hold. The hold itself is unchanged, 24 hours from the failure."
    )
    demo.say("  We wait for its end.")
    case_id = day_ago.case_id()
    asked = question(demo, case_id, 2 * PATIENCE)
    earlier = held(demo, case_id)
    end = datetime.fromtimestamp(day_ago.failed_at + DAY, UTC)
    demo.checked(
        earlier is not None
        and moment(earlier["decided_at"]) < end <= moment(asked["requested_at"]),
        f"it was held too, and a person was asked only after {end:%d %B, %H:%M:%S} UTC",
    )
    demo.say(f"  ReclaimRail asks a person: {asked['request_reason']}, {asked['status']}")
    demo.checked(
        asked["request_reason"] == "uncertain_failure" and asked["decided_at"] is None,
        "nobody has decided yet, and nothing goes on without a decision",
    )
    nothing_was_asked(demo, day_ago, case_id, before)
    demo.say("  The person looks at Razorpay and says yes.")
    after_the_yes(demo, day_ago, case_id)
    demo.checked(
        "until " in day_ago.letter() and day_ago.shown["deliveries"] == [],
        "after the yes one letter leaves, and nothing is delivered before a payment",
    )
    wait_for("the word of the shop about its letter", lambda: day_ago.told("written"))
    demo.letters += [(customer, 0), (day_ago, 1)]
    demo.keep_trace("E2-unclear-failure", day_ago, case_id)


def after_the_yes(demo: Demo, customer: Customer, case_id: str) -> None:
    """A yes ends when the evidence behind it changes, also when it only got newer. Then the person
    is asked again. Nothing leaves in between."""
    for _ in range(MOST_ASKED_AGAIN + 1):
        asked = question(demo, case_id)
        if (
            demo.says_yes(asked)
            and wait_for(
                "the letter, or a new question",
                lambda: customer.shown["inbox"] or demo.approvals(case_id),
            )
            == customer.shown["inbox"]
        ):
            return
        customer.has_letters(0)
    raise NotAsTold("a person was asked again and again")


def held(demo: Demo, case_id: str) -> dict[str, Any] | None:
    found = demo.read(f"/recovery/dashboard/cases/{case_id}/decisions")["decisions"]
    return next((item for item in found if "uncertain_failure_hold" in item["reasons"]), None)


def late_success(demo: Demo) -> None:
    demo.say("STORY 6: a late success, and the open link is withdrawn")
    known = set(demo.of_razorpay()["links"])
    before = demo.money_requests()
    run = demo.send(
        f"{demo.api}/payment-lab/runs",
        {"client_request_id": str(uuid4()), "mode": "guided"},
        **{"X-ReclaimRail-Lab-Token": demo.lab},
    )
    order_id, amount = run["checkout"]["order_id"], run["checkout"]["amount_minor"]
    path = f"/payment-lab/runs/{run['payment_lab_run_id']}"
    demo.say(f"  A payment of {rupees(amount)} from the Payment Lab fails clearly.")
    failed = demo.pays(order_id, "failed", method="netbanking", reason=NO_MONEY)

    def link_step() -> dict[str, Any] | None:
        steps = demo.read(path)["actions"]
        return next((step for step in steps if step["provider_action_id"]), None)

    step = wait_for("the Payment Link", link_step)
    name = step["provider_action_id"]
    demo.say(f"  ReclaimRail makes one Payment Link: {step['provider_action_status']}")
    links = demo.of_razorpay()["links"]
    demo.checked(
        set(links) - known == {name}
        and (links[name]["status"], links[name]["amount"]) == ("created", amount),
        "the simulated Razorpay has this one link, open, for the same amount",
    )
    demo.say("  Now the first payment succeeds after all, late. The link would take money twice.")
    demo.pays(order_id, "captured", payment_id=failed["id"])
    wait_for(
        "the end of the link", lambda: demo.of_razorpay()["links"][name]["status"] == "cancelled"
    )

    def recorded() -> bool:
        after = link_step()
        return after is not None and after["provider_action_status"] == "cancelled"

    wait_for("the withdrawn link in the product", recorded)
    demo.checked(True, "the link is cancelled at the simulated Razorpay and in the product")
    demo.checked(
        demo.money_requests() == [*before, ORDER, LINK],
        "the simulated Razorpay was asked for this order and this link, and for no other",
    )
    case_id = case_of_link(demo, name)
    demo.checked(
        demo.case(case_id)["recovery_case"]["status"] == "cancelled",
        "the case is closed, and nobody is asked again",
    )
    demo.checked(
        demo.ledger("recovered", case_id) == [] and demo.ledger("at_risk", case_id) == [],
        "it is no longer at risk, and ReclaimRail takes no credit for it",
    )


def case_of_link(demo: Demo, name: str) -> str:
    for item in demo.read("/recovery/dashboard/cases", limit="50")["items"]:
        steps = demo.case(item["recovery_case_id"])["actions"]
        if name in [step["provider_action_id"] for step in steps]:
            return str(item["recovery_case_id"])
    raise NotAsTold("the product shows no case for its Payment Link")


def high_value(demo: Demo) -> None:
    demo.say("STORY 7: a high amount waits for a person")
    customer = Customer.buys(demo, "saree")
    before = demo.money_requests()
    demo.say(
        f"  A customer buys {customer.number} for {rupees(customer.amount)}. It fails clearly."
    )
    customer.pays("failed", age=10 * MINUTE, reason=NO_MONEY)
    case_id = customer.case_id()
    asked = question(demo, case_id)
    demo.say(f"  ReclaimRail asks a person: {asked['request_reason']}, {asked['status']}")
    demo.checked(
        asked["threshold_minor"] == 1_000_000 and asked["amount_minor"] == customer.amount,
        f"from {rupees(1_000_000)} on a person decides, also after a clear failure",
    )
    nothing_was_asked(demo, customer, case_id, before)
    demo.waiting.append(Waiting(customer, case_id, asked["approval_id"]))
    demo.letters.append((customer, 0))


def at_the_end(
    demo: Demo, recovered: Recovered, asked_before: list[str], credited_before: int
) -> None:
    demo.say(f"AT THE END: nothing more is played. We look again after {LOOK_AGAIN_AFTER} seconds.")
    time.sleep(LOOK_AGAIN_AFTER)
    # Before the look, because a question that was asked again needs a minute, and time goes on.
    now_open = {
        each.case_id: question(demo, each.case_id) for each in demo.waiting if each.approval_id
    }
    demo.say(f"  It is {datetime.now(UTC):%H:%M:%S} UTC.")
    demo.checked(
        sorted(demo.money_requests()) == sorted([*asked_before, *WHOLE_PLAY]),
        "in this whole play Razorpay was asked for ten first orders and one link, no more",
    )
    for each in demo.waiting:
        if each.approval_id is None:
            demo.say(f"  {each.customer.number}, still inside the 24 hours:")
            demo.checked(
                demo.approvals(each.case_id) == [], "nobody is asked to decide before the hold ends"
            )
        else:
            demo.say(f"  {each.customer.number}, waiting for a person:")
            still_open(demo, each, now_open[each.case_id])
        nothing_was_begun(demo, each.customer, each.case_id)
    for customer, number in demo.letters:
        customer.has_letters(number)
    demo.checked(
        True,
        "in the test inbox no customer has a letter more: "
        + ", ".join(f"{customer.number} {number}" for customer, number in demo.letters),
    )
    one_credit(demo, recovered)
    demo.checked(
        len(demo.ledger("recovered")) == credited_before + 1,
        "the whole ledger has one credit more than before this play",
    )
    money_matches(demo)


def still_open(demo: Demo, each: Waiting, now: dict[str, Any]) -> None:
    """The first question, or the same one asked again after Razorpay was read once more.

    The product ends a question when the evidence behind it changes, also when it only got newer. It
    then plans the case again and asks again. So nobody decides on something that is out of date.
    """
    if now["approval_id"] != each.approval_id:
        ended = demo.approvals(each.case_id, "invalidated")
        demo.checked(
            each.approval_id in [item["approval_id"] for item in ended]
            and {item["invalidation_reason"] for item in ended} == {"payment_evidence_changed"}
            and all(item["decided_at"] is None for item in ended)
            and len(ended) <= MOST_ASKED_AGAIN,
            "Razorpay was read again meanwhile, so the first question ended and was asked again",
        )
    demo.checked(
        now["decided_at"] is None
        and len(demo.approvals(each.case_id)) == 1
        and not demo.approvals(each.case_id, "approved")
        and not demo.approvals(each.case_id, "rejected"),
        "one question to a person is still open, and nobody has decided",
    )


def money_matches(demo: Demo) -> None:
    """All pages. Each page names the last purchase on it, and the last page names none."""
    verdicts: Counter[str] = Counter()
    seen: list[str] = []
    more: dict[str, str] = {}
    while True:
        page = demo.read("/recovery/money-check", account_id=demo.account, limit="200", **more)
        verdicts.update(page["verdicts"])
        after = page["next_after"]
        if after is None:
            break
        if after in seen:
            raise NotAsTold("the check of the money names the same page twice")
        seen.append(after)
        more = {"after": after}
    demo.checked(
        verdicts["matches"] == verdicts.total() > 0,
        f"calculated again from the notices alone, all {verdicts['matches']} purchases match",
    )


def main() -> int:
    demo = Demo.from_environment(dict(os.environ))
    try:
        demo.say("Nothing here is real: no money, no bank, no Razorpay, no customer.")
        wait_for("nine healthy workers", lambda: demo.read("/health/workers")["healthy_count"] == 9)
        demo.checked(True, "the nine workers run")
        if demo.web:
            demo.checked(ask(f"{demo.web}/access", headers={})[0] == 200, "the pages answer")
        asked_before, credited_before = demo.money_requests(), len(demo.ledger("recovered"))
        # First of all, because this one needs its time.
        day_ago = Customer.buys(demo, "shirt")
        day_ago.failed_at = day_ago.pays("failed", age=NEARLY_A_DAY, reason=TIMED_OUT)["created_at"]
        recovered = clear_failure(demo)
        look_again = already_paid(demo)
        stop(demo)
        harmless(demo)
        look_again()
        unclear_failure(demo, day_ago)
        late_success(demo)
        high_value(demo)
        at_the_end(demo, recovered, asked_before, credited_before)
    except (NotAsTold, OSError, KeyError, ValueError) as error:
        what = str(error) if isinstance(error, NotAsTold) else type(error).__name__
        print(f"SIMULATED | NOT AS TOLD: {what}", file=sys.stderr, flush=True)
        return 1
    demo.say("All seven stories ended as told.")
    demo.say(
        f"Look yourself: {os.environ['DEMO_SHOWN_WEB_URL']} (the access code is in demo/web.env)"
    )
    demo.say(f"The sample shop: {os.environ['DEMO_SHOWN_SHOP_URL']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
