"""What the kept copies say about the open questions T-137, T-135, T-173 and T-174. It reads files
only.

What nobody saw is "NOT SEEN" and never "no". It draws no conclusion for the product: whether a rule
changes is decided by the owner.
"""

import dataclasses
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import combinations
from typing import Any, Final

from studies.test_mode_run.look import rupees
from studies.test_mode_run.redaction import REMOVED

NOT_SEEN = "NOT SEEN"
CANNOT_SAY = "cannot be said"
SECOND: Final = timedelta(seconds=1)
# The product takes an answer from less than this after another word for one that may be old.
MAY_BE_OLD: Final = timedelta(minutes=5)
Line = dict[str, Any]


def _entities(lines: list[Line], kind: str) -> Iterator[tuple[Line, dict[str, Any]]]:
    """Every copy of this kind of object, from events and from answers."""
    letters = {"payment": "pay_", "payment_link": "plink_", "refund": "rfnd_", "order": "order_"}
    for line in lines:
        copy = line.get("redacted_copy")
        if not isinstance(copy, dict):
            continue
        inside = copy["payload"].values() if line["what"] == "event" else copy.get("items", [copy])
        for each in inside:
            if isinstance(each, dict) and str(each.get("id", "")).startswith(letters[kind]):
                yield line, each


def _held(values: list[Any]) -> str:
    """Whether a field was filled, over all copies."""
    if not values:
        return NOT_SEEN
    filled = [each for each in values if each not in (None, "", [], {})]
    if not filled:
        return f"empty ({len(values)} looked at)"
    shown = sorted({"there, but not in a form of ours" if v == REMOVED else str(v) for v in filled})
    return f"filled in {len(filled)} of {len(values)}: {', '.join(shown)}"


def _labels(lines: list[Line]) -> dict[str, str]:
    """L1, P1 and so on, by the short name that stands in the copies."""
    found: dict[str, str] = {}
    for line in lines:
        copy = line.get("redacted_copy")
        if line["what"] == "event":
            for kind, label in (line.get("labels") or {}).items():
                about = line["redacted_copy"]["payload"].get(kind)
                if about and label:
                    found[str(about.get("id"))] = label
        elif isinstance(copy, dict) and copy.get("id"):
            found[str(copy["id"])] = line["label"]
    return found


def _about_links(lines: list[Line]) -> list[str]:
    """T-137: what connects a payment with the link it was made on."""
    pairs: dict[str, set[str]] = defaultdict(set)
    for line in lines:
        payload = (line.get("redacted_copy") or {}).get("payload") or {}
        if line["what"] == "event" and {"payment", "payment_link"} <= set(payload):
            pairs[payload["payment_link"]["id"]].add(payload["payment"]["id"])
    in_events = {link: set(found) for link, found in pairs.items()}
    in_answers: dict[str, set[str]] = defaultdict(set)
    links: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for line, link in _entities(lines, "payment_link"):
        links[link["id"]].append((line["what"], link))
        for each in link.get("payments") or []:
            if isinstance(each, dict) and (each.get("payment_id") or each.get("id")):
                paid_by = each.get("payment_id") or each["id"]
                pairs[link["id"]].add(paid_by)
                in_answers[link["id"]].add(paid_by)
    labels = _labels(lines)
    said = ["T-137. Which field connects a payment with its link?"]
    if not pairs:
        return [*said, f"  {NOT_SEEN}: no paid link in this evidence"]
    for name, payments in sorted(pairs.items()):
        said.append(f"  Link {name}, paid by {', '.join(sorted(payments))}")
        for where, seen in (("an event", in_events.get(name)), ("an answer", in_answers.get(name))):
            both = ", ".join(sorted(seen or [])) or NOT_SEEN
            said.append(f"    pair of payment and link in {where}: {both}")
        for source in ("event", "answer"):
            # The payment's own events, without the one that names the link beside it.
            alone = [
                each
                for line, each in _entities(lines, "payment")
                if line["what"] == source
                and each["id"] in payments
                and (source == "answer" or "payment_link" not in line["redacted_copy"]["payload"])
            ]
            for field in ("order_id", "invoice_id", "description"):
                held = _held([each.get(field) for each in alone])
                said.append(f"    payment, {source}: {field} {held}")
            told = [each["description"] for each in alone if each.get("description")]
            naming = sum(each in {f"#{name}", f"#{labels.get(name)}"} for each in told)
            said.append(
                f"    payment, {source}: description names this link "
                + (f"({labels.get(name)}) in {naming} of {len(alone)}" if alone else NOT_SEEN)
            )
            notes = [each.get("notes") for each in alone]
            ours = [
                each.get("recovery_action_id") if isinstance(each, dict) else each for each in notes
            ]
            said.append(f"    payment, {source}: notes.recovery_action_id {_held(ours)}")
            orders = {each.get("order_id") for each in alone} - {None}
            of_order = [
                each.get("notes")
                for line, each in _entities(lines, "order")
                if line["what"] == source and each["id"] in orders
            ]
            action = [
                each.get("recovery_action_id") if isinstance(each, dict) else each
                for each in of_order
            ]
            said.append(f"    its order, {source}: notes.recovery_action_id {_held(action)}")
            own = [each for what, each in links[name] if what == source]
            for field in ("reference_id", "order_id"):
                said.append(
                    f"    link, {source}: {field} {_held([each.get(field) for each in own])}"
                )
    return said


def _when(line: Line) -> datetime:
    """An event has the time of Razorpay, in whole seconds, and so has an answer if Razorpay named
    it. Otherwise it is the time of this computer."""
    if line["what"] == "event" and isinstance(at := line["redacted_copy"].get("created_at"), int):
        return datetime.fromtimestamp(at, UTC)
    return datetime.fromisoformat(line.get("their_time") or line["at"])


@dataclass
class _Refund:
    name: str
    amount: int
    made_at: datetime | None = None
    states: list[str] = dataclasses.field(default_factory=list)
    # From its own events. An answer shows only that it had ended by then.
    failed_at: datetime | None = None
    ended_at: datetime | None = None


@dataclass
class _Total:
    """What one word says about the total of a payment."""

    at: datetime
    source: str
    amount: int
    # The refund that an event is about. It was certainly made by then.
    about: str | None = None

    def is_after(self, refund: _Refund) -> bool | None:
        """Whether this refund was made by then. None: in the same second, so nobody can say."""
        if refund.name == self.about:
            return True
        if refund.made_at is None or refund.made_at == self.at.replace(microsecond=0):
            return None
        return refund.made_at < self.at


@dataclass
class _Look:
    """One `look` at a payment: its total, its refunds, and its total once more."""

    at: datetime
    moment: str
    totals: list[int]
    # By the clock of Razorpay. Otherwise it is the one of this computer.
    their_clock: bool
    # State and amount of each refund. None: the list did not come.
    listed: dict[str, tuple[str, int]] | None = None


@dataclass
class _Payment:
    name: str
    refunds: dict[str, _Refund] = dataclasses.field(default_factory=dict)
    totals: list[_Total] = dataclasses.field(default_factory=list)
    looks: list[_Look] = dataclasses.field(default_factory=list)

    def amounts(self, at: datetime | None = None) -> dict[str, int]:
        """Of every refund, or of those that were made by then."""
        return {
            name: each.amount
            for name, each in self.refunds.items()
            if at is None or each.made_at is None or each.made_at <= at
        }


def _payments(lines: list[Line]) -> list[_Payment]:
    """Every payment with a refund, with all words about it in the order of their time."""
    found: dict[str, _Payment] = {}
    for line, copy in _entities(lines, "refund"):
        name, amount = copy.get("payment_id"), copy.get("amount")
        if not name or not isinstance(amount, int):
            continue
        payment = found.setdefault(name, _Payment(name))
        refund = payment.refunds.setdefault(copy["id"], _Refund(copy["id"], amount))
        if isinstance(made := copy.get("created_at"), int):
            refund.made_at = datetime.fromtimestamp(made, UTC)
        if (state := str(copy.get("status"))) not in refund.states:
            refund.states.append(state)
        kind = line["redacted_copy"]["event"] if line["what"] == "event" else None
        if kind in {"refund.processed", "refund.failed"}:
            refund.ended_at = min(refund.ended_at or _when(line), _when(line))
            if kind == "refund.failed":
                refund.failed_at = _when(line)
    # The list of the refunds names its payment only through the look that it belongs to.
    looks: dict[Any, _Look] = {}
    whose = {
        line.get("look"): line["redacted_copy"]["id"]
        for line, _ in _entities(lines, "payment")
        if line["what"] == "answer" and "id" in line["redacted_copy"]
    }
    for line in lines:
        number = line.get("look")
        if line["what"] != "answer" or line["status"] != 200 or whose.get(number) not in found:
            continue
        copy = line["redacted_copy"]
        moment = line.get("moment") or "no moment given"
        if number not in looks:
            looks[number] = _Look(_when(line), moment, [], bool(line.get("their_time")))
            found[whose[number]].looks.append(looks[number])
        if isinstance(total := copy.get("amount_refunded"), int):
            looks[number].totals.append(total)
        elif "items" in copy:
            looks[number].listed = {
                each["id"]: (str(each.get("status")), each["amount"])
                for each in copy["items"]
                if each.get("id") and isinstance(each.get("amount"), int)
            }
    for line, copy in _entities(lines, "payment"):
        total = copy.get("amount_refunded")
        # Of one event sent to product and shop, one copy is enough.
        if copy["id"] in found and isinstance(total, int) and line.get("to") != "shop":
            source = (
                f"event {line['redacted_copy']['event']}"
                if line["what"] == "event"
                else f"answer, {line.get('moment') or 'no moment given'}"
            )
            beside = line["redacted_copy"].get("payload", {}).get("refund") or {}
            found[copy["id"]].totals.append(_Total(_when(line), source, total, beside.get("id")))
    for payment in found.values():
        payment.totals.sort(key=lambda each: each.at)
        payment.looks.sort(key=lambda each: each.at)
    return sorted(found.values(), key=lambda each: each.name)


def _mixes(total: int, amounts: dict[str, int]) -> list[set[str]]:
    """Which refunds make up this total, each as a whole. More than one mix: nobody can say."""
    return [
        set(some)
        for size in range(len(amounts) + 1)
        for some in combinations(sorted(amounts), size)
        if sum(amounts[each] for each in some) == total
    ]


def _made_of(total: int, amounts: dict[str, int]) -> str:
    mixes = _mixes(total, amounts)
    if not mixes:
        return "no mix of whole refunds makes this total"
    if len(mixes) > 1:
        return f"which refunds are in it {CANNOT_SAY}: more than one mix makes this total"
    return f"holds {' and '.join(sorted(mixes[0])) or 'no refund'}"


def _agree(look: _Look) -> str:
    """Whether the list of the refunds explains the total beside it."""
    if look.listed is None or len(look.totals) < 2:
        return f"whether list and total agree {CANNOT_SAY}: an answer is missing"
    if look.totals[0] != look.totals[-1]:
        return (
            f"whether list and total agree {CANNOT_SAY}: the total changed to "
            f"{rupees(look.totals[-1])} while we asked"
        )
    mixes = _mixes(look.totals[0], {name: amount for name, (_, amount) in look.listed.items()})
    if len(mixes) > 1:
        return f"whether list and total agree {CANNOT_SAY}: more than one mix makes this total"
    if not mixes:
        return "list and total DO NOT AGREE: no mix of whole refunds makes this total"
    states = {name: state for name, (state, _) in look.listed.items()}
    wrong = [f"{each} failed and is in it" for each in mixes[0] if states[each] == "failed"] + [
        f"{each} is processed and is not in it"
        for each, state in states.items()
        if state == "processed" and each not in mixes[0]
    ]
    if wrong:
        return f"list and total DO NOT AGREE: {', '.join(sorted(wrong))}"
    under_way = [
        f"{each} ({state}) is {'' if each in mixes[0] else 'not '}in it"
        for each, state in sorted(states.items())
        if state not in {"failed", "processed"}
    ]
    return "list and total agree" + (f"; {', '.join(under_way)}" if under_way else "")


def _side_by_side(one: _Refund, other: _Refund) -> bool | None:
    """Whether the second was made before the first had ended. None: nobody can say."""
    if one.made_at is None or other.made_at is None:
        return None
    if other.made_at < one.made_at:
        one, other = other, one
    assert one.made_at is not None and other.made_at is not None
    if one.ended_at is None:
        # Its end was seen without a time, or not at all.
        return None if {"processed", "failed"} & set(one.states) else True
    # Both are whole seconds.
    return None if one.ended_at == other.made_at else other.made_at < one.ended_at


def _about_refunds(payments: list[_Payment]) -> list[str]:
    """T-135: how the returned total of a payment moves while refunds are made, done or fail."""
    said = ["T-135. How does the returned total of a payment move?"]
    if not payments:
        return [*said, f"  {NOT_SEEN}: no refund in this evidence"]
    for payment in payments:
        amounts = payment.amounts()
        said.append(f"  Payment {payment.name}")
        for name, each in payment.refunds.items():
            made = f", made {each.made_at:%H:%M:%S}" if each.made_at else ""
            said.append(
                f"    refund {name} of {rupees(each.amount)}{made}: {', then '.join(each.states)}"
            )
        for total in payment.totals:
            said.append(
                f"    {total.at:%H:%M:%S} UTC  {total.source}: {rupees(total.amount)}, "
                + _made_of(total.amount, payment.amounts(total.at))
            )
        if not payment.totals:
            said.append(f"    the total: {NOT_SEEN}")
            continue
        parts = sorted(
            {
                each.amount
                for each in payment.totals
                if not _mixes(each.amount, payment.amounts(each.at))
            }
        )
        said.append(
            "    a total that holds only a part of a refund, or one that nobody named: "
            + (", ".join(rupees(each) for each in parts) if parts else "none in what was seen")
        )
        for one, other in combinations(payment.refunds.values(), 2):
            beside = _side_by_side(one, other)
            word = {True: "yes", False: f"{NOT_SEEN}, one had ended before", None: CANNOT_SAY}
            said.append(f"    {one.name} and {other.name} open side by side: {word[beside]}")
            only_one = [
                each
                for each in payment.totals
                if len(mixes := _mixes(each.amount, amounts)) == 1
                and len(mixes[0] & {one.name, other.name}) == 1
                and each.is_after(one) is not False
                and each.is_after(other) is not False
            ]
            sure = sum(bool(each.is_after(one) and each.is_after(other)) for each in only_one)
            said.append(
                "    a total with only one of these two, after both were made: "
                + (f"seen {sure} times" if sure else NOT_SEEN)
                + (
                    f". Of {len(only_one) - sure} more it {CANNOT_SAY}: the same second"
                    if len(only_one) > sure
                    else ""
                )
            )
        failed = {name for name, each in payment.refunds.items() if "failed" in each.states}
        if not failed:
            said.append(f"    the total after a failed refund: {NOT_SEEN}, none failed")
            continue
        last = payment.totals[-1]
        since = [each.failed_at for each in payment.refunds.values() if each.failed_at]
        if since and last.at < max(since):
            said.append(f"    the total after a failed refund: {NOT_SEEN}")
            continue
        mixes = _mixes(last.amount, amounts)
        with_it = [each for each in mixes if each & failed]
        said.append(
            f"    the last total, {rupees(last.amount)}, "
            + (
                "is made by no mix of whole refunds"
                if not mixes
                else "can be explained without the refund that failed"
                if not with_it
                else "still contains the refund that failed"
                if len(with_it) == len(mixes)
                else f"{CANNOT_SAY}: it can be explained with and without the refund that failed"
            )
        )
    return said


def _since(at: datetime, failed_at: datetime, unsure: timedelta) -> tuple[bool | None, str]:
    """Whether a word is from after the failure. None: too close to say it."""
    apart = at - failed_at
    seconds = abs(int(apart.total_seconds()))
    text = f"{seconds // 60}:{seconds % 60:02}"
    if apart >= unsure:
        return True, f"{text} after the failure"
    if apart <= -unsure:
        return False, f"{text} before the failure"
    return None, f"{text} from the failure, which was first {CANNOT_SAY}"


def _own_words(verified: list[Line], payment: str) -> list[tuple[datetime, int]]:
    """The answers to the product's own questions that it stored, as `verify` kept them last."""
    newest = verified[-1]["purchases"] if verified else []
    return [
        (datetime.fromisoformat(word["heard_at"]), total)
        for row in newest
        for each in row.get("refunds", [])
        if each["id"] == payment
        for word in each["words"]
        if word["asked_by_us"]
        and isinstance(
            total := word["redacted_copy"]["payload"]["payment"].get("amount_refunded"), int
        )
    ]


def _clocks_apart(lines: list[Line]) -> timedelta | None:
    """At most how far the clock of this computer and Razorpay's are apart, from our looks."""
    apart = [
        abs(datetime.fromisoformat(line["at"]) - datetime.fromisoformat(line["their_time"]))
        for line in lines
        if line["what"] == "answer" and line.get("their_time")
    ]
    return max(apart, default=None)


def _about_failed(
    payments: list[_Payment], verified: list[Line], apart: timedelta | None
) -> list[str]:
    """T-173 and T-174: what total and list say around a failed refund, and when we asked."""
    said = ["T-173 and T-174. What do Razorpay's answers say around a failed refund?"]
    failures = [
        (payment, each)
        for payment in payments
        for each in payment.refunds.values()
        if "failed" in each.states
    ]
    if not failures:
        return [*said, f"  {NOT_SEEN}: no failed refund in this evidence"]
    said.append(
        "  The clocks of this computer and of Razorpay: "
        + (f"{NOT_SEEN}" if apart is None else f"at most {apart.total_seconds():.1f} s apart")
    )
    for payment, refund in failures:
        amounts = payment.amounts()
        said.append(f"  Payment {payment.name}, refund {refund.name} of {rupees(refund.amount)}")
        if refund.failed_at is None:
            said.append(f"    when it failed: {NOT_SEEN}, no event refund.failed. So before and")
            said.append(f"    after {CANNOT_SAY}")
            continue
        said.append(f"    failed at {refund.failed_at:%H:%M:%S} UTC, says the event")
        # The time of our own question is the one of this computer, and only its beginning.
        unsure = timedelta(days=1) if apart is None else SECOND + apart
        after: list[tuple[timedelta, int, str]] = []
        for look in payment.looks:
            since, when = _since(look.at, refund.failed_at, SECOND if look.their_clock else unsure)
            total = look.totals[0] if look.totals else None
            listed = [f"{name} {state}" for name, (state, _) in sorted((look.listed or {}).items())]
            said.append(
                f"    {look.at:%H:%M:%S} UTC  look '{look.moment}', {when}: total {rupees(total)}, "
                f"list: {', '.join(listed) or ('empty' if look.listed == {} else NOT_SEEN)}. "
                + _agree(look)
            )
            if since and total is not None:
                after.append((look.at - refund.failed_at, total, "look"))
        own = _own_words(verified, payment.name)
        for at, total in own:
            since, when = _since(at, refund.failed_at, unsure)
            said.append(
                f"    {at:%H:%M:%S} UTC  ReclaimRail's own question began, {when}: total "
                f"{rupees(total)}, {_made_of(total, amounts)}"
            )
            if since:
                after.append((at - refund.failed_at, total, "own question"))
        if not own:
            said.append(
                f"    ReclaimRail's own questions: {NOT_SEEN}"
                + ("" if verified else ", run 'verify' first")
                + ". An answer that told it nothing new is not stored"
            )
        mixes = [_mixes(total, amounts) for _, total, _ in after]
        higher = [
            each
            for each, found in zip(after, mixes, strict=True)
            if found and all(refund.name in mix for mix in found)
        ]
        lower = sum(bool(found) and all(refund.name not in mix for mix in found) for found in mixes)
        unclear = len(after) - len(higher) - lower
        said.append(
            "    an answer from after the failure that still holds this refund (T-174): "
            + (
                f"{len(higher)} of {len(after)}, the last one "
                f"{int(max(each[0] for each in higher).total_seconds())} s after it"
                if higher
                else f"{NOT_SEEN} in {len(after)} answers. That does not say that it never happens"
            )
            + (f". Of {unclear} more it {CANNOT_SAY}" if unclear else "")
        )
        late = [each for each in after if each[0] > MAY_BE_OLD and each[2] == "look"]
        said.append(
            "    a look more than 5 minutes after the failure (T-173): "
            + (f"yes, the last total was {rupees(late[-1][1])}" if late else NOT_SEEN)
        )
        for result in verified:
            for row in result["purchases"]:
                if any(each["id"] == payment.name for each in row.get("refunds", [])):
                    said.append(
                        f"    {result['at'][11:19]} UTC  verify: {row['verdict']}"
                        + (f" ({', '.join(row['findings'])})" if row["findings"] else "")
                    )
    return said


def answers(lines: list[Line], verified: list[Line] | None = None) -> list[str]:
    """``verified``: what `verify` kept, the oldest first."""
    verified = verified or []
    kinds = sorted({line["kind"] for line in [*lines, *verified]})
    if not kinds:
        return ["There is no evidence yet"]
    if len(kinds) > 1:
        return ["STOP: this folder mixes simulated and Test Mode evidence. It proves nothing"]
    refused = sum(line["what"] == "refused" for line in lines)
    events = [line for line in lines if line["what"] == "event"]
    payments = _payments(lines)
    said = [
        f"Evidence: {kinds[0]}. {len(events)} events with a right signature, {refused} refused.",
        "The copies are redacted, so they are no signed originals.",
        *_about_links(lines),
        *_about_refunds(payments),
        *_about_failed(payments, verified, _clocks_apart(lines)),
    ]
    return [f"{kinds[0]} | {line}" for line in said]
