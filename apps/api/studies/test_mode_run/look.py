"""Asks Razorpay about one payment, link or order and keeps a redacted copy of the answer.

It only reads, only with a Test Mode key, and one command asks at most three things. Every question
is counted before it is sent, so a lost answer counts too. After "too many requests" it asks nothing
for ten minutes.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import httpx2

from app.core.config import Settings
from app.integrations.razorpay.orders import RAZORPAY_API_BASE_URL
from app.integrations.razorpay.test_mode import test_mode_credentials
from studies.test_mode_run import redaction
from studies.test_mode_run.store import Store

MAX_QUESTIONS = 90
QUIET = timedelta(minutes=10)
# What is asked about each kind, by the letter of its label.
PATHS = {
    # The payment twice: only if its total is the same before and after the list of the refunds, the
    # two can be compared.
    "P": ("/v1/payments/{}", "/v1/payments/{}/refunds", "/v1/payments/{}"),
    "L": ("/v1/payment_links/{}",),
    "O": ("/v1/orders/{}", "/v1/orders/{}/payments"),
    "R": ("/v1/refunds/{}",),
}
MOMENTS = ("before", "during", "after", "later")


class NotAsked(RuntimeError):
    """No question left this computer. The text says why."""


def may_ask(store: Store, number: int, now: datetime) -> None:
    lines = store.lines()
    asked = sum(line["what"] == "question" for line in lines)
    if asked + number > MAX_QUESTIONS:
        raise NotAsked(f"The limit of {MAX_QUESTIONS} questions for one run is reached")
    for line in lines:
        if line["what"] == "answer" and line["status"] == 429:
            free = datetime.fromisoformat(line["at"]) + QUIET
            if now < free:
                raise NotAsked(f"Razorpay said 'too many requests'. Not before {free:%H:%M:%S} UTC")


async def look(store: Store, settings: Settings, label: str, moment: str | None) -> list[str]:
    """``moment``: before, during, after or later than a refund. It is what the person says, not a
    finding."""
    name = store.known().get(label)
    if name is None:
        raise NotAsked(f"{label} is not known. 'list' shows what the door has seen")
    if label in store.only_in_a_text():
        # Whoever wrote the text, it is not proven to be the number of a link.
        raise NotAsked(f"{label} stands only in the text of a payment. No link of Razorpay has it")
    credentials = test_mode_credentials(settings)
    if credentials is None:
        raise NotAsked("There is no Test Mode key with its secret in the settings")
    paths = PATHS[label[0]]
    may_ask(store, len(paths), datetime.now(UTC))
    said = []
    # The number of the first question. The answers of one look belong together.
    number = 1 + sum(line["what"] == "question" for line in store.lines())
    async with httpx2.AsyncClient(
        base_url=RAZORPAY_API_BASE_URL,
        auth=httpx2.BasicAuth(*credentials),
        timeout=15,
        follow_redirects=False,
    ) as client:
        for path in paths:
            asked: dict[str, Any] = {
                "look": number,
                "label": label,
                "path": path.format("..."),
                "moment": moment,
            }
            store.add("question", **asked)
            try:
                answer = await client.get(path.format(name))
                raw = answer.json() if answer.status_code == 200 else None
            except (httpx2.HTTPError, ValueError) as error:
                store.add("no_answer", **asked, why=type(error).__name__)
                said.append(f"{label}: no usable answer ({type(error).__name__})")
                break
            remember(store, raw)
            copy = redaction.answer(raw, store.label_of_text)
            store.add(
                "answer",
                **asked,
                status=answer.status_code,
                their_time=their_time(answer.headers.get("Date")),
                redacted_copy=copy,
            )
            said.append(
                f"{label}: {path.format('...')} answered {answer.status_code}. {told(copy)}"
            )
            if answer.status_code != 200:
                break
    return said


def their_time(said: str | None) -> str | None:
    """When Razorpay answered, by its own clock, in whole seconds. Its events use that clock too."""
    try:
        return parsedate_to_datetime(said or "").astimezone(UTC).isoformat()
    except (ValueError, OverflowError):
        return None


def remember(store: Store, raw: Any) -> None:
    """New names in an answer get a label, for example the payment of a link."""
    inside = raw.get("items") if isinstance(raw, dict) else None
    for each in inside if isinstance(inside, list) else [raw]:
        if not isinstance(each, dict):
            continue
        store.label(each.get("id"))
        store.label(each.get("order_id"))
        payments = each.get("payments")
        for payment in payments if isinstance(payments, list) else [payments]:
            if isinstance(payment, dict):
                store.label(payment.get("payment_id"))


def told(copy: Any) -> str:
    """One short sentence for the screen."""
    if not isinstance(copy, dict):
        return ""
    if "items" in copy:
        each = [f"{item.get('status')} {rupees(item.get('amount'))}" for item in copy["items"]]
        return f"{len(each)} in the list: {'; '.join(each)}" if each else "The list is empty"
    text = f"{copy.get('status')}, {rupees(copy.get('amount'))}"
    if copy.get("amount_refunded") is not None:
        text += f", returned in all {rupees(copy['amount_refunded'])}"
    return text


def rupees(minor: Any) -> str:
    return f"Rs {minor / 100:,.2f}" if isinstance(minor, int) else "no amount"


def ask(store: Store, settings: Settings, label: str, moment: str | None) -> list[str]:
    return asyncio.run(look(store, settings, label, moment))
