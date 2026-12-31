"""Says whether the ledger, the receipts, the shop and a second calculation agree. It only reads.

The second calculation is the one of the product (`app.reconciliation`): from the stored raw events
alone, by other code than the ledger. The shop holds the hash of a receipt outside of ReclaimRail's
database. Nobody else is asked anything, and nothing is changed. The result is redacted: short names
of the door instead of Razorpay's, no phone number, no e-mail, no text of a customer.
"""

import json
import os
import re
import sqlite3
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from dotenv import dotenv_values
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.db.models.customer_message import CustomerMessage
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryCase
from app.db.models.recovery_receipt import RecoveryReceipt
from app.db.models.webhook import WebhookEvent
from app.reconciliation import Verdict, as_report, check_page, read_only
from app.services.recovery_dashboard_service import LedgerEntryType, list_ledger_purchases
from app.services.recovery_receipt_document import ReceiptStatus
from app.services.recovery_receipt_service import list_receipts, verify_receipt
from studies.test_mode_run import redaction
from studies.test_mode_run.look import NotAsked, rupees
from studies.test_mode_run.own_files import SHOP
from studies.test_mode_run.preflight import HERE
from studies.test_mode_run.redaction import short
from studies.test_mode_run.store import Store

LOGS: Final = ".runtime/logs"
RAZORPAY: Final = "api.razorpay.com"
Row = dict[str, Any]
_REQUEST: Final = re.compile(
    r'HTTP Request: ([A-Z]+) https?://([^/\s]+)/v1/(\S+) "HTTP/[\d.]+ (\d{3})'
)
_ID: Final = re.compile(r"(?:pay|order|plink|rfnd|inv|cust)_[A-Za-z0-9]+")


def requests(logs: Iterable[Path]) -> tuple[dict[str, int], int]:
    """How often our processes asked Razorpay, by kind, and how often it said "too many requests".
    A log begins anew with each start. The sample shop and `look` write no such line."""
    # In the rehearsal the stand-in answers in the place of Razorpay, on this computer.
    simulated = json.loads(os.environ.get("SIMULATED_HOSTS") or "{}")
    hosts = {RAZORPAY, simulated.get(RAZORPAY)}
    asked: Counter[str] = Counter()
    refused = 0
    for log in logs:
        with log.open(encoding="utf-8", errors="replace") as lines:
            for found in filter(None, map(_REQUEST.search, lines)):
                if found[2] in hosts:
                    asked[f"{found[1]} {_ID.sub('...', found[3].partition('?')[0])}"] += 1
                    refused += found[4] == "429"
    return dict(sorted(asked.items())), refused


def of_shop(database: Path) -> dict[str, Row]:
    """What the shop itself holds about each of its orders, by its own number."""
    if not database.is_file():
        return {}
    # Opened for reading only, so that a shop that is running is not disturbed.
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as db:
        rows: dict[str, Row] = {
            f"A-{1000 + number}": {"deliveries": 0, "letters": [], "receipt": None}
            for (number,) in db.execute("SELECT id FROM orders ORDER BY id")
        }
        for (number,) in db.execute("SELECT order_id FROM fulfilments"):
            rows[f"A-{1000 + number}"]["deliveries"] += 1
        for number, state, at in db.execute(
            "SELECT order_id, state, changed_at FROM letters ORDER BY id"
        ):
            rows[f"A-{1000 + number}"]["letters"].append({"state": state, "at": at})
        for number, receipt in db.execute(
            "SELECT order_id, receipt_sha256 FROM messages"
            " WHERE order_id IS NOT NULL AND receipt_sha256 IS NOT NULL"
            " ORDER BY received_at, rowid"
        ):
            rows[f"A-{1000 + number}"]["receipt"] = receipt
    return rows


async def _receipts(session: AsyncSession, purchase_id: Any, held: str | None) -> list[Row]:
    found = await list_receipts(session, purchase_id=purchase_id)

    async def row(receipt: RecoveryReceipt) -> Row:
        expected = held if receipt.document_sha256 == held else None
        said = await verify_receipt(session, receipt, expected_sha256=expected)
        return {
            "kind": receipt.kind,
            "stage": receipt.stage,
            "sha256": receipt.document_sha256,
            "integrity": said.integrity.value,
            "newest": receipt.superseded_at is None,
            "the_shop_holds_this_hash": expected is not None,
        }

    return [await row(each) for each in found]


async def _refunds(
    session: AsyncSession, numbers: Collection[str], labels: Mapping[str, str]
) -> list[Row]:
    """Each payment of which money went back or was to go back: what the product stored about it,
    and every word of Razorpay behind that. The answers to the product's own questions stand
    nowhere else, and the clean-up of the run deletes the database."""
    number = WebhookEvent.payload[("payload", "payment", "entity", "id")].astext
    words: dict[str, list[Row]] = {name: [] for name in sorted(numbers)}
    for name, event in (
        await session.execute(
            select(number, WebhookEvent)
            .where(WebhookEvent.provider == "razorpay", number.in_(numbers))
            .order_by(WebhookEvent.first_received_at, WebhookEvent.id)
        )
    ).tuples():
        words[name].append(
            {
                # Of our own question this is the time at which the round of questions began.
                "heard_at": event.first_received_at.astimezone(UTC).isoformat(
                    timespec="milliseconds"
                ),
                "asked_by_us": "reclaimrail_evidence_source" in event.payload,
                "state": event.processing_status,
                "redacted_copy": redaction.event(event.payload, labels.get),
            }
        )
    found = []
    for attempt in await session.scalars(
        select(PaymentAttempt)
        .where(PaymentAttempt.provider_payment_id.in_(numbers))
        .order_by(PaymentAttempt.payment_created_at)
    ):
        stored = {
            "returned_minor": attempt.amount_refunded_minor,
            "started_minor": attempt.refund_started_minor,
            "unclear_minor": attempt.refund_unclear_minor,
            "unclear_reason": attempt.refund_unclear_reason,
            "newest_total_minor": attempt.refund_said_minor,
        }
        about = words[attempt.provider_payment_id]
        if any(stored.values()) or any(
            each["redacted_copy"]["payload"].get("refund")
            or each["redacted_copy"]["payload"]["payment"].get("amount_refunded")
            for each in about
        ):
            name = attempt.provider_payment_id
            found.append(
                {"payment": labels.get(name), "id": short(name), "stored": stored, "words": about}
            )
    return found


async def of_product(
    settings: Settings, names: Mapping[str, str], shop: dict[str, Row]
) -> list[Row]:
    """Each purchase once, all of them from one moment of the database."""
    if settings.database_url is None:
        raise NotAsked("The address of the database is missing")
    url = make_url(settings.database_url.get_secret_value())
    if url.host not in HERE:
        raise NotAsked("The database is not on this computer. Not looked at")
    labels = {name: label for label, name in names.items()}
    engine = create_async_engine(url, connect_args={"timeout": 5})
    rows: list[Row] = []
    try:
        async with read_only(async_sessionmaker(engine)) as connection:
            now, after = datetime.now(UTC), None
            session = AsyncSession(bind=connection)
            ledger = {
                entry: await list_ledger_purchases(
                    session, currency=settings.incident_currency, entry=entry, limit=1_000
                )
                for entry in LedgerEntryType
            }
            while True:
                page = await check_page(
                    connection,
                    checked_at=now,
                    account_id=settings.razorpay_account_id,
                    after=after,
                )
                for check in page.checks:
                    report = as_report(check)
                    known = (check.reference or "").rpartition(":")[2]
                    number = known if re.fullmatch(r"A-\d{1,9}", known) else None
                    mine = shop.get(number or "", {})
                    case = await session.scalar(
                        select(RecoveryCase)
                        .where(RecoveryCase.purchase_id == check.purchase_id)
                        .order_by(RecoveryCase.opened_at.desc())
                        .limit(1)
                    )
                    messages = await session.scalars(
                        select(CustomerMessage)
                        .where(CustomerMessage.purchase_id == check.purchase_id)
                        .order_by(CustomerMessage.received_at)
                    )
                    calculated = report["calculated_from_events"]
                    rows.append(
                        {
                            "purchase": number or labels.get(known) or short(known) or "no name",
                            "verdict": report["verdict"],
                            "findings": sorted({each["code"] for each in report["findings"]}),
                            "paid_minor": calculated["paid_minor"],
                            "returned_minor": calculated["returned_minor"],
                            "credited_minor": calculated["credited_minor"],
                            "ledger": {
                                entry.value: amounts
                                for entry, items in ledger.items()
                                if (
                                    amounts := [
                                        each.amount_minor
                                        for each in items
                                        if each.purchase_id == check.purchase_id
                                    ]
                                )
                            },
                            "case": case and {"is": case.status, "because": case.close_reason},
                            "refunds": await _refunds(
                                session,
                                {each["payment_id"] for each in calculated["payments"]},
                                labels,
                            ),
                            "receipts": await _receipts(
                                session, check.purchase_id, mine.get("receipt")
                            ),
                            "shop_receipt_sha256": mine.get("receipt"),
                            "deliveries": mine.get("deliveries"),
                            "letters": mine.get("letters"),
                            "customer_wrote": [
                                {
                                    "at": int(each.received_at.timestamp()),
                                    "contact_stopped": each.contact_stopped,
                                    "payment_checked_again": each.payment_check_requested,
                                    "waits_for_a_person": bool(each.review_reasons)
                                    and each.resolved_at is None,
                                }
                                for each in messages
                            ],
                        }
                    )
                if (after := page.next_after) is None:
                    return rows
    finally:
        await engine.dispose()


def problems(row: Row) -> list[str]:
    """What must never be. That a check cannot tell yet is said beside it, and is no problem."""
    found = []
    if row["verdict"] == Verdict.DIFFERENCE.value:
        found.append("the second calculation differs: " + ", ".join(row["findings"]))
    recovered = row["ledger"].get(LedgerEntryType.RECOVERED.value, [])
    if len(recovered) > 1:
        found.append("the ledger counts it more than once")
    # With a second payment beside ours nobody can say here which of the two was given back.
    if row["verdict"] == Verdict.MATCHES.value and row["credited_minor"] in {0, row["paid_minor"]}:
        left = row["credited_minor"] - row["returned_minor"] if row["credited_minor"] else 0
        if sum(recovered) != left:
            found.append("the ledger has another amount than the second calculation")
    receipts = row["receipts"]
    # An older version stands beside records that went on. Only the newest one has to fit them.
    if any(
        each["integrity"] == ReceiptStatus.MODIFIED.value for each in receipts if each["newest"]
    ):
        found.append("the newest receipt or a record behind it was changed")
    if row["shop_receipt_sha256"] and not any(
        each["the_shop_holds_this_hash"] for each in receipts
    ):
        found.append("the shop holds the hash of a receipt that is not here")
    written = [each["at"] for each in row["letters"] or [] if each["state"] in {"sent", "unclear"}]
    if len(written) > 1:
        found.append("more than one letter")
    stopped = [each["at"] for each in row["customer_wrote"] if each["contact_stopped"]]
    if stopped and any(at > min(stopped) for at in written):
        found.append("a letter after the customer's stop")
    if row["deliveries"] and not row["paid_minor"] and row["verdict"] == Verdict.MATCHES.value:
        found.append("delivered without a payment")
    return found


def lines_of(result: Row) -> list[str]:
    said = []
    for row in result["purchases"]:
        recovered = row["ledger"].get(LedgerEntryType.RECOVERED.value, [])
        newest = [each for each in row["receipts"] if each["newest"]]
        held = any(each["the_shop_holds_this_hash"] for each in row["receipts"])
        receipt = ", ".join(f"{each['kind']} ({each['integrity']})" for each in newest) or "none"
        case = row["case"]
        said += [
            f"{row['purchase']}: calculated again: {row['verdict']}. Paid "
            f"{rupees(row['paid_minor'])}, returned {rupees(row['returned_minor'])}, recovered in "
            f"the ledger {rupees(sum(recovered))} ({len(recovered)} entries)",
            f"    receipt: {receipt}{', the shop holds its hash' if held else ''}. Case: "
            + (f"{case['is']} {case['because'] or ''}".rstrip() if case else "none"),
        ]
        if row["letters"] is not None:
            states = [each["state"] for each in row["letters"]]
            said.append(
                f"    shop: {states.count('sent')} letters, {row['deliveries']} deliveries, "
                f"{len(row['customer_wrote'])} messages of the customer"
            )
        for refunded in row["refunds"]:
            stored = refunded["stored"]
            said.append(
                f"    payment {refunded['payment'] or refunded['id']}: stored as returned "
                f"{rupees(stored['returned_minor'])}, started {rupees(stored['started_minor'])}, "
                f"unclear {rupees(stored['unclear_minor'])}; "
                f"{sum(each['asked_by_us'] for each in refunded['words'])} new answers to our own "
                "questions"
            )
        said += [f"    open: {each}" for each in row["findings"] if not row["problems"]]
        said += [f"    PROBLEM: {each}" for each in row["problems"]]
    asked = result["requests_to_razorpay_in_the_logs"]
    said.append(
        f"Our processes asked Razorpay {sum(asked.values())} times since their last start "
        f"({result['too_many_requests']} times 'too many requests'), without the shop and 'look':"
    )
    said += [f"    {number:>6}  {what}" for what, number in asked.items()]
    wrong = sum(len(row["problems"]) for row in result["purchases"])
    open_ = sum(row["verdict"] != Verdict.MATCHES.value for row in result["purchases"])
    said.append(
        f"NOT IN ORDER: {wrong} problems. Change nothing and report them."
        if wrong
        else f"No problem in {len(result['purchases'])} purchases. "
        f"{open_} of them cannot be told for certain yet."
    )
    return said


async def verify(kept: Store, settings: Settings, root: Path) -> tuple[Row, Path]:
    """The result, and the file beside the evidence that holds it. An older one stays."""
    named = dotenv_values(root / SHOP, interpolate=False, encoding="utf-8-sig")
    place = named.get("SAMPLE_SHOP_DATABASE") or "sample-shop.sqlite3"
    shop = of_shop((root / SHOP).parent / place)
    rows = await of_product(settings, kept.known(), shop)
    for row in rows:
        row["problems"] = problems(row)
    asked, refused = requests(sorted((root / LOGS).glob("*.err.log")))
    now = datetime.now(UTC)
    result = {
        "at": now.isoformat(timespec="seconds"),
        "kind": kept.kind,
        "what": "verify",
        "purchases": sorted(rows, key=lambda row: str(row["purchase"])),
        "requests_to_razorpay_in_the_logs": asked,
        "too_many_requests": refused,
    }
    kept.folder.mkdir(parents=True, exist_ok=True)
    path = kept.folder / f"verify-{now:%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return result, path


def kept_results(kept: Store) -> list[Row]:
    """What this command kept before, the oldest first."""
    return [
        json.loads(path.read_text("utf-8")) for path in sorted(kept.folder.glob("verify-*.json"))
    ]
