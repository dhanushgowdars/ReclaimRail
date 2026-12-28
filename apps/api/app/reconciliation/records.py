"""Reads raw events and stored results. Plain SQL with names of columns, so that no model, query or
helper of the product stands between the database and this check. Every statement is a SELECT."""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.reconciliation.events import RawEvent, Word, read_event

Row = Mapping[str, Any]

# Orders that were found to be one purchase point at it, sometimes over several steps.
_FAMILY: Final = """
WITH RECURSIVE family (id, root_id) AS (
    SELECT id, id FROM purchases WHERE id = ANY(:roots)
    UNION
    SELECT purchases.id, family.root_id
    FROM purchases JOIN family ON purchases.joined_into_id = family.id
)
"""
_PURCHASES: Final = f"""{_FAMILY}
SELECT family.root_id, purchases.id, reference_type, provider_reference, account_id, amount_minor,
    currency, status, paid_source, paid_provider_payment_id, paid_recovery_case_id,
    possible_double_payment_at, possible_double_payment_id, joined_into_id, joined_at
FROM purchases JOIN family ON family.id = purchases.id
"""  # noqa: S608
_CASES: Final = f"""{_FAMILY}
SELECT family.root_id, recovery_cases.id, payment_attempt_id, status, amount_minor, currency,
    active_payment_link_id
FROM recovery_cases JOIN family ON family.id = recovery_cases.purchase_id
"""  # noqa: S608
_ATTEMPTS: Final = """
SELECT id, provider_payment_id, provider_order_id, purchase_id, amount_minor, currency,
    current_state, amount_refunded_minor, refund_started_minor, refund_unclear_minor
FROM payment_attempts
WHERE provider = 'razorpay' AND (
    purchase_id = ANY(:purchases) OR id = ANY(:attempts) OR provider_payment_id = ANY(:payments)
)
"""
_OF_CASES: Final = {
    "actions": """
        SELECT id, recovery_case_id, provider_action_id, provider_order_id
        FROM recovery_actions WHERE recovery_case_id = ANY(:cases)
    """,
    "outcomes": """
        SELECT id, recovery_case_id, recovery_action_id, payment_link_id, provider_outcome_id,
            status, attribution, currency, gross_recovered_minor, reversed_minor,
            duplicate_collection_prevented_minor
        FROM recovery_outcomes WHERE recovery_case_id = ANY(:cases) ORDER BY id
    """,
    "addresses": """
        SELECT id, recovery_case_id, recovery_action_id, provider_order_id, amount_minor, currency,
            opened_at, expires_at, ended_at, reported_payment_id
        FROM resume_sessions WHERE recovery_case_id = ANY(:cases) ORDER BY id
    """,
}
_CREDITS: Final = """
SELECT id, purchase_id, provider_payment_id, recovery_case_id, recovery_action_id, basis,
    amount_minor, currency
FROM recovery_credits WHERE purchase_id = ANY(:purchases) ORDER BY id
"""
# The last word that the shop got or will get. One that was taken back told it nothing.
_RESULTS: Final = """
SELECT DISTINCT ON (purchase_id) id, purchase_id, sequence, created_at, message
FROM merchant_deliveries
WHERE purchase_id = ANY(:purchases) AND kind = 'purchase.result' AND status <> 'cancelled'
ORDER BY purchase_id, sequence DESC
"""
_ROOT_OF: Final = """
WITH RECURSIVE up (reference, id, joined_into_id) AS (
    SELECT provider_reference, id, joined_into_id FROM purchases
    WHERE provider = 'razorpay' AND provider_reference = ANY(:references)
    UNION
    SELECT up.reference, purchases.id, purchases.joined_into_id
    FROM purchases JOIN up ON purchases.id = up.joined_into_id
)
SELECT reference, id, EXISTS (SELECT 1 FROM recovery_cases WHERE purchase_id = up.id) AS has_case
FROM up WHERE joined_into_id IS NULL
"""
_ROOT_BY_ID: Final = """
WITH RECURSIVE up (id, joined_into_id) AS (
    SELECT id, joined_into_id FROM purchases WHERE id = :id
    UNION
    SELECT purchases.id, purchases.joined_into_id
    FROM purchases JOIN up ON purchases.id = up.joined_into_id
)
SELECT id FROM up WHERE joined_into_id IS NULL
"""
# One look at the events. All words about a payment are wanted, also those that do not name its
# order, so the payments that were found by their order are searched by their own number too.
_EVENTS: Final = """
WITH named AS MATERIALIZED (
    SELECT id,
        payload #>> '{payload,payment,entity,id}' AS payment_id,
        payload #>> '{payload,payment,entity,order_id}' AS order_id,
        payload #>> '{payload,payment,entity,notes,recovery_action_id}' AS action_id,
        payload #>> '{payload,payment_link,entity,id}' AS link_id
    FROM webhook_events
    WHERE provider = 'razorpay' AND split_part(event_type, '.', 1) = ANY(:families)
), wanted AS (
    SELECT id, payment_id FROM named
    WHERE order_id = ANY(:orders) OR payment_id = ANY(:payments)
        OR action_id = ANY(:actions) OR link_id = ANY(:links)
)
SELECT id, provider_event_id, event_type, payload, processing_status, first_received_at
FROM webhook_events
WHERE id IN (
    SELECT id FROM wanted
    UNION
    SELECT named.id FROM named JOIN wanted USING (payment_id)
)
ORDER BY first_received_at, id
"""
_NEXT_PAGE: Final = """
SELECT id FROM purchases
WHERE joined_into_id IS NULL AND provider = 'razorpay'
    AND (CAST(:account AS text) IS NULL OR account_id = :account)
    AND (CAST(:after AS uuid) IS NULL OR id > :after)
ORDER BY id LIMIT :size
"""


@dataclass(slots=True)
class Stored:
    """What the product stored about one purchase."""

    root: Row
    # The purchase itself and every order that was joined into it.
    purchases: list[Row] = field(default_factory=list)
    cases: dict[UUID, Row] = field(default_factory=dict)
    actions: dict[UUID, Row] = field(default_factory=dict)
    outcomes: list[Row] = field(default_factory=list)
    addresses: list[Row] = field(default_factory=list)
    credits: list[Row] = field(default_factory=list)
    attempts: dict[str, Row] = field(default_factory=dict)
    result: Row | None = None

    @property
    def purchase_ids(self) -> set[UUID]:
        return {row["id"] for row in self.purchases}


@dataclass(slots=True)
class Facts:
    stored: Stored
    words: list[Word] = field(default_factory=list)
    # To which purchase the orders and payments in the events belong, as far as we stored it.
    root_of: Mapping[str, UUID] = field(default_factory=dict)
    # Those of these purchases that have no recovery case. Such a row is made for every new order.
    without_case: frozenset[UUID] = frozenset()


async def root_of_purchase(connection: AsyncConnection, purchase_id: UUID) -> UUID | None:
    """The purchase itself, or the one into which this order was joined."""
    rows = await _rows(connection, _ROOT_BY_ID, id=purchase_id)
    return rows[0]["id"] if rows else None


async def _rows(connection: AsyncConnection, statement: str, **values: Any) -> list[Row]:
    return [dict(row) for row in (await connection.execute(text(statement), values)).mappings()]


async def next_purchases(
    connection: AsyncConnection, *, account_id: str | None, after: UUID | None, size: int
) -> list[UUID]:
    rows = await _rows(connection, _NEXT_PAGE, account=account_id, after=after, size=size)
    return [row["id"] for row in rows]


def _texts(rows: Collection[Row], *names: str) -> set[str]:
    return {str(row[name]) for row in rows for name in names if row.get(name) is not None}


async def _load_stored(connection: AsyncConnection, roots: Sequence[UUID]) -> dict[UUID, Stored]:
    purchases = await _rows(connection, _PURCHASES, roots=list(roots))
    found = {row["id"]: Stored(root=row) for row in purchases if row["id"] == row["root_id"]}
    root_of = {row["id"]: row["root_id"] for row in purchases}
    for row in purchases:
        found[row["root_id"]].purchases.append(row)
    root_of_case: dict[UUID, UUID] = {}
    cases = await _rows(connection, _CASES, roots=list(roots))
    for row in cases:
        root_of_case[row["id"]] = row["root_id"]
        found[row["root_id"]].cases[row["id"]] = row
    of_cases = {
        name: await _rows(connection, statement, cases=list(root_of_case))
        for name, statement in _OF_CASES.items()
    }
    for row in of_cases["actions"]:
        found[root_of_case[row["recovery_case_id"]]].actions[row["id"]] = row
    for row in of_cases["outcomes"]:
        found[root_of_case[row["recovery_case_id"]]].outcomes.append(row)
    for row in of_cases["addresses"]:
        found[root_of_case[row["recovery_case_id"]]].addresses.append(row)
    for row in await _rows(connection, _CREDITS, purchases=list(root_of)):
        found[root_of[row["purchase_id"]]].credits.append(row)
    for row in await _rows(connection, _RESULTS, purchases=list(root_of)):
        stored = found[root_of[row["purchase_id"]]]
        if stored.result is None or row["purchase_id"] == stored.root["id"]:
            stored.result = row
    return found


async def load_facts(connection: AsyncConnection, roots: Sequence[UUID]) -> list[Facts]:
    """Everything about these purchases, seen at one moment if the transaction allows that."""
    stored = await _load_stored(connection, roots)
    everything = stored.values()
    purchases = [row for each in everything for row in each.purchases]
    actions = [row for each in everything for row in each.actions.values()]
    orders = [row for row in purchases if row["reference_type"] == "order"]
    without_order = [row for row in purchases if row["reference_type"] == "payment"]
    # The payments that something stored speaks of. Each needs a raw event as its proof.
    claimed = (
        _texts(purchases, "paid_provider_payment_id", "possible_double_payment_id")
        | _texts([row for each in everything for row in each.credits], "provider_payment_id")
        | _texts(without_order, "provider_reference")
        | _texts([each.result["message"] for each in everything if each.result], "payment_id")
    )
    case_attempts = [
        row["payment_attempt_id"] for each in everything for row in each.cases.values()
    ]
    attempts = await _rows(
        connection,
        _ATTEMPTS,
        purchases=[row["id"] for row in purchases],
        attempts=case_attempts,
        payments=list(claimed),
    )
    events = [
        RawEvent(
            id=row["id"],
            name=row["provider_event_id"],
            kind=row["event_type"],
            payload=row["payload"],
            status=row["processing_status"],
            heard_at=row["first_received_at"],
        )
        for row in await _rows(
            connection,
            _EVENTS,
            families=["payment", "refund", "payment_link"],
            orders=list(
                _texts(orders, "provider_reference") | _texts(actions, "provider_order_id")
            ),
            payments=list(claimed | _texts(attempts, "provider_payment_id")),
            actions=list(_texts(actions, "id")),
            links=list(_texts(actions, "provider_action_id")),
        )
    ]
    words = [word for event in events if (word := read_event(event)) is not None]
    in_events = {
        name
        for word in words
        for name in (getattr(word, "payment_id", None), getattr(word, "order_id", None))
        if name is not None
    }
    # A payment may be stored somewhere else than its event says. Then its row is needed too.
    known = {row["provider_payment_id"] for row in attempts}
    attempts += [
        row
        for row in await _rows(
            connection, _ATTEMPTS, purchases=[], attempts=[], payments=list(in_events - known)
        )
        if row["provider_payment_id"] not in known
    ]
    homes = await _rows(connection, _ROOT_OF, references=list(in_events))
    return _together(
        stored,
        attempts=attempts,
        words=words,
        root_of={row["reference"]: row["id"] for row in homes},
        without_case=frozenset(row["id"] for row in homes if not row["has_case"]),
    )


def _together(
    stored: Mapping[UUID, Stored],
    *,
    attempts: Sequence[Row],
    words: Sequence[Word],
    root_of: Mapping[str, UUID],
    without_case: frozenset[UUID],
) -> list[Facts]:
    """Give each purchase the words that name it. A word that two of them claim goes to both."""
    of_payment: dict[str, set[UUID]] = defaultdict(set)
    of_link: dict[str, set[UUID]] = defaultdict(set)
    of_action: dict[str, UUID] = {}
    by_number = {row["provider_payment_id"]: row for row in attempts}
    for root_id, each in stored.items():
        for row in attempts:
            if row["purchase_id"] in each.purchase_ids:
                of_payment[row["provider_payment_id"]].add(root_id)
        claimed = _texts(each.purchases, "paid_provider_payment_id", "possible_double_payment_id")
        claimed |= _texts(each.credits, "provider_payment_id")
        claimed |= _texts([each.result["message"]] if each.result else [], "payment_id")
        for number in claimed:
            of_payment[number].add(root_id)
        for action in each.actions.values():
            of_action[str(action["id"])] = root_id
            if action["provider_action_id"] is not None:
                of_link[action["provider_action_id"]].add(root_id)
    for word in words:
        payment_id = getattr(word, "payment_id", None)
        if payment_id is None:
            continue
        for reference in (payment_id, getattr(word, "order_id", None)):
            if reference is not None and reference in root_of:
                of_payment[payment_id].add(root_of[reference])
        action_id = getattr(word, "action_id", None)
        if str(action_id) in of_action:
            of_payment[payment_id].add(of_action[str(action_id)])
    found = {
        root_id: Facts(stored=each, root_of=root_of, without_case=without_case)
        for root_id, each in sorted(stored.items())
    }
    for word in words:
        roots = of_payment.get(getattr(word, "payment_id", None) or "", set()) | of_link.get(
            getattr(word, "link_id", None) or "", set()
        )
        for root_id in roots & found.keys():
            found[root_id].words.append(word)
    for root_id, facts in found.items():
        wanted = {name for name, roots in of_payment.items() if root_id in roots}
        case_attempts = {row["payment_attempt_id"] for row in facts.stored.cases.values()}
        facts.stored.attempts = {
            name: row
            for name, row in by_number.items()
            if name in wanted or row["id"] in case_attempts
        }
    return list(found.values())
