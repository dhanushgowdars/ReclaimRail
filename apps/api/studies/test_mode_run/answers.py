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
# As in `app/reconciliation/money.py`: what stands in an event is read a moment after its time, and
# of the product's own question only the beginning of the round is known.
EVENT_MAY_BE_LATER: Final = timedelta(seconds=10)
ANSWER_MAY_BE_LATER: Final = timedelta(hours=1)
# Longer than a run: two times that nobody can compare.
UNKNOWN: Final = timedelta(days=30)
ENDED: Final = {"processed", "failed"}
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


@dataclass(frozen=True)
class _Time:
    """When something was so, by Razorpay's clock: at the earliest `low`, at the latest `high`."""

    at: datetime
    low: datetime
    high: datetime
    # `at` is by the clock of Razorpay. Otherwise by the one of this computer.
    theirs: bool = True
    # When our question left and its answer came, both by the clock of this computer.
    asked: datetime | None = None
    came: datetime | None = None

    def is_after(self, second: datetime) -> bool | None:
        """Against something that happened within this whole second. None: nobody can say."""
        return True if self.low >= second + SECOND else False if self.high <= second else None

    def is_asked_after(self, other: "_Time") -> bool:
        """The question left after that answer had come, or the times do not touch."""
        in_turn = self.asked is not None and other.came is not None and self.asked >= other.came
        return in_turn or self.low >= other.high


def _moment(seconds: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(seconds, UTC) if isinstance(seconds, int) else None
    except (ValueError, OverflowError, OSError):
        return None


def _with_questions(lines: list[Line]) -> list[Line]:
    """Each answer with the time at which its own question left."""
    asked: dict[Any, str] = {}
    found = []
    for line in lines:
        key = line.get("look"), line.get("label")
        if line["what"] == "question":
            asked[key] = line["at"]
        elif line["what"] == "answer" and key in asked:
            found.append(line | {"asked_at": asked.pop(key)})
            continue
        found.append(line)
    return found


class _Clock:
    """Puts the times of both computers on the clock of Razorpay."""

    def __init__(self, lines: list[Line]) -> None:
        # How much Razorpay's clock is ahead of ours. Its time stands for a whole second between
        # question and answer.
        ahead: list[timedelta] = []
        for line in lines:
            if line.get("asked_at") and line.get("their_time"):
                theirs = datetime.fromisoformat(line["their_time"])
                ahead += [
                    theirs - datetime.fromisoformat(line["at"]),
                    theirs + SECOND - datetime.fromisoformat(line["asked_at"]),
                ]
        self.is_known = bool(ahead)
        self.least, self.most = (min(ahead), max(ahead)) if ahead else (-UNKNOWN, UNKNOWN)

    @property
    def apart(self) -> timedelta:
        return max(abs(self.least), abs(self.most))

    def own_round(self, began: datetime) -> _Time:
        """An answer to a question of the product. Only the beginning of its round is known."""
        return _Time(
            began, began + self.least, began + self.most + ANSWER_MAY_BE_LATER, theirs=False
        )

    def of(self, line: Line) -> _Time:
        here = datetime.fromisoformat(line["at"])
        if line["what"] == "event":
            at = _moment(line["redacted_copy"].get("created_at"))
            if at is None:
                return _Time(here, here - UNKNOWN, here + self.most, theirs=False)
            return _Time(at, at, at + EVENT_MAY_BE_LATER)
        asked = datetime.fromisoformat(line["asked_at"]) if line.get("asked_at") else None
        if line.get("their_time"):
            at = datetime.fromisoformat(line["their_time"])
            # The question left at most one round trip before.
            way = here - asked if asked is not None and asked <= here else UNKNOWN
            return _Time(at, at - way, at + SECOND, asked=asked, came=here)
        low = here - UNKNOWN if asked is None else asked + self.least
        return _Time(here, low, here + self.most, theirs=False, asked=asked, came=here)


@dataclass
class _Refund:
    name: str
    amount: int
    made_at: datetime | None = None
    states: list[str] = dataclasses.field(default_factory=list)
    # From its own events, in whole seconds.
    failed_at: datetime | None = None
    ended_at: datetime | None = None
    # Answers that already showed it as failed.
    shown_failed: list[_Time] = dataclasses.field(default_factory=list)


@dataclass
class _Total:
    """What one word says about the total of a payment."""

    time: _Time
    source: str
    amount: int
    # The refund that an event is about. It was certainly made by then.
    about: str | None = None
    tells_failure: bool = False

    def is_after(self, refund: _Refund) -> bool | None:
        """Whether this refund was made by then. None: nobody can say."""
        if refund.name == self.about:
            return True
        return None if refund.made_at is None else self.time.is_after(refund.made_at)

    def is_after_failure(self, refund: _Refund) -> bool:
        """Only if it is certain."""
        return (
            (self.tells_failure and refund.name == self.about)
            or (refund.failed_at is not None and self.time.is_after(refund.failed_at) is True)
            or any(self.time.is_asked_after(shown) for shown in refund.shown_failed)
        )


@dataclass
class _Look:
    """One `look` at a payment: its total, its refunds, and its total once more."""

    moment: str
    times: list[_Time] = dataclasses.field(default_factory=list)
    totals: list[_Total] = dataclasses.field(default_factory=list)
    # State and amount of each refund. None: the list did not come.
    listed: dict[str, tuple[str, int]] | None = None

    @property
    def time(self) -> _Time:
        """From its first question to its last answer."""
        return dataclasses.replace(self.times[0], high=self.times[-1].high)

    @property
    def changed(self) -> bool:
        return len({each.amount for each in self.totals}) > 1


@dataclass
class _Payment:
    name: str
    refunds: dict[str, _Refund] = dataclasses.field(default_factory=dict)
    totals: list[_Total] = dataclasses.field(default_factory=list)
    looks: list[_Look] = dataclasses.field(default_factory=list)

    def mixes(self, total: _Total | None, amount: int) -> list[set[str]]:
        """Which of its refunds make up this amount. ``total``: only those that may have been made
        by then."""
        return _mixes(
            amount,
            {
                name: each.amount
                for name, each in self.refunds.items()
                if total is None or total.is_after(each) is not False
            },
        )

    def made_of(self, total: _Total) -> str:
        mixes = self.mixes(total, total.amount)
        if not mixes and self.mixes(None, total.amount):
            return f"what it holds {CANNOT_SAY}: only a refund that was made later would fit"
        if not mixes:
            return "no mix of whole refunds makes this total"
        if len(mixes) > 1:
            return f"which refunds are in it {CANNOT_SAY}: more than one mix makes this total"
        names = [
            name
            + (
                " (made shortly after)"
                if total.time.theirs
                and (made := self.refunds[name].made_at)
                and made > total.time.at
                else ""
            )
            for name in sorted(mixes[0])
        ]
        return f"holds {' and '.join(names) or 'no refund'}"


def _payments(lines: list[Line], clock: _Clock) -> list[_Payment]:
    """Every payment with a refund, with all words about it in the order of their time."""
    found: dict[str, _Payment] = {}
    for line, copy in _entities(lines, "refund"):
        name, amount = copy.get("payment_id"), copy.get("amount")
        if not name or not isinstance(amount, int):
            continue
        payment = found.setdefault(name, _Payment(name))
        refund = payment.refunds.setdefault(copy["id"], _Refund(copy["id"], amount))
        refund.made_at = _moment(copy.get("created_at")) or refund.made_at
        if (state := str(copy.get("status"))) not in refund.states:
            refund.states.append(state)
        if line["what"] == "answer":
            if state == "failed":
                refund.shown_failed.append(clock.of(line))
            continue
        kind, at = line["redacted_copy"]["event"], _moment(line["redacted_copy"].get("created_at"))
        if at is not None and kind in {"refund.processed", "refund.failed"}:
            refund.ended_at = min(refund.ended_at or at, at)
            if kind == "refund.failed":
                refund.failed_at = min(refund.failed_at or at, at)
        if kind == "refund.failed" and "failed" not in refund.states:
            refund.states.append("failed")
    # The list of the refunds names its payment only through the look that it belongs to. Two looks
    # at the same time could have one number, but not one label too.
    whose = {
        (line["look"], line.get("label")): copy["id"]
        for line, copy in _entities(lines, "payment")
        if line["what"] == "answer" and "look" in line and "id" in line["redacted_copy"]
    }
    looks: dict[Any, _Look] = {}
    for line in lines:
        key = line.get("look"), line.get("label")
        if line["what"] != "answer" or line["status"] != 200 or whose.get(key) not in found:
            continue
        copy, time = line["redacted_copy"], clock.of(line)
        if key not in looks:
            looks[key] = _Look(line.get("moment") or "no moment given")
            found[whose[key]].looks.append(looks[key])
        looks[key].times.append(time)
        if isinstance(total := copy.get("amount_refunded"), int):
            looks[key].totals.append(_Total(time, "look", total))
        elif "items" in copy:
            looks[key].listed = {
                each["id"]: (str(each.get("status")), each["amount"])
                for each in copy["items"]
                if each.get("id") and isinstance(each.get("amount"), int)
            }
    for line, copy in _entities(lines, "payment"):
        total = copy.get("amount_refunded")
        # Of one event sent to product and shop, one copy is enough.
        if copy["id"] in found and isinstance(total, int) and line.get("to") != "shop":
            kind = line["redacted_copy"].get("event") if line["what"] == "event" else None
            source = (
                f"event {kind}" if kind else f"answer, {line.get('moment') or 'no moment given'}"
            )
            beside = line["redacted_copy"].get("payload", {}).get("refund") or {}
            found[copy["id"]].totals.append(
                _Total(clock.of(line), source, total, beside.get("id"), kind == "refund.failed")
            )
    for payment in found.values():
        payment.totals.sort(key=lambda each: each.time.at)
        payment.looks.sort(key=lambda each: each.time.at)
    return sorted(found.values(), key=lambda each: each.name)


def _mixes(total: int, amounts: dict[str, int]) -> list[set[str]]:
    """Which refunds make up this total, each as a whole. More than one mix: nobody can say."""
    return [
        set(some)
        for size in range(len(amounts) + 1)
        for some in combinations(sorted(amounts), size)
        if sum(amounts[each] for each in some) == total
    ]


def _agree(look: _Look) -> str:
    """Whether the list of the refunds explains the total beside it."""
    if look.listed is None or len(look.totals) != 2:
        return f"whether list and total agree {CANNOT_SAY}: an answer is missing"
    if look.changed:
        return (
            f"whether list and total agree {CANNOT_SAY}: the total changed to "
            f"{rupees(look.totals[-1].amount)} while we asked"
        )
    amounts = {name: amount for name, (_, amount) in look.listed.items()}
    mixes = _mixes(look.totals[0].amount, amounts)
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
        if state not in ENDED
    ]
    return "list and total agree" + (f"; {', '.join(under_way)}" if under_way else "")


def _side_by_side(one: _Refund, other: _Refund, looks: list[_Look]) -> bool | None:
    """Whether the second was made before the first had ended. None: nobody can say."""
    if one.made_at is None or other.made_at is None:
        return None
    if other.made_at < one.made_at:
        one, other = other, one
    assert one.made_at is not None and other.made_at is not None
    # An end that nobody saw may have come at any time.
    by_times = (
        None
        if one.ended_at is None or one.ended_at == other.made_at
        else other.made_at < one.ended_at
    )
    # A list that already has the second and shows the first as open. Made in one second, nobody
    # knows which was the first, so both have to be open.
    in_a_list = any(
        look.listed is not None
        and {one.name, other.name} <= set(look.listed)
        and look.listed[one.name][0] not in ENDED
        and (one.made_at < other.made_at or look.listed[other.name][0] not in ENDED)
        for look in looks
    )
    if in_a_list:
        # An event that says the opposite: then the list was old, or the event is wrong.
        return None if by_times is False else True
    return by_times


def _after_failures(payment: _Payment, failed: list[_Refund]) -> str:
    """The newest total that is certainly from after every failure."""
    after = [each for each in payment.totals if all(map(each.is_after_failure, failed))]
    if not after:
        return (
            f"    the total after a failed refund: {NOT_SEEN}, no total is certainly from after it"
        )
    last = after[-1]
    if any(
        each.amount != last.amount and not last.time.is_asked_after(each.time) for each in after
    ):
        return (
            f"    which total after a failed refund is the last {CANNOT_SAY}: "
            "different ones are too close in time"
        )
    mixes = payment.mixes(None, last.amount)
    with_it = [each for each in mixes if each & {refund.name for refund in failed}]
    return f"    the last total, {rupees(last.amount)}, " + (
        "is made by no mix of whole refunds"
        if not mixes
        else "can be explained without the refund that failed"
        if not with_it
        else "still contains the refund that failed"
        if len(with_it) == len(mixes)
        else f"{CANNOT_SAY}: it can be explained with and without the refund that failed"
    )


def _about_refunds(payments: list[_Payment]) -> list[str]:
    """T-135: how the returned total of a payment moves while refunds are made, done or fail."""
    said = ["T-135. How does the returned total of a payment move?"]
    if not payments:
        return [*said, f"  {NOT_SEEN}: no refund in this evidence"]
    for payment in payments:
        said.append(f"  Payment {payment.name}")
        for name, each in payment.refunds.items():
            made = f", made {each.made_at:%H:%M:%S}" if each.made_at else ""
            said.append(
                f"    refund {name} of {rupees(each.amount)}{made}: seen as "
                + ", ".join(each.states)
            )
        for total in payment.totals:
            clock = "" if total.time.theirs else " (clock of this computer)"
            said.append(
                f"    {total.time.at:%H:%M:%S} UTC{clock}  {total.source}: {rupees(total.amount)}, "
                + payment.made_of(total)
            )
        if not payment.totals:
            said.append(f"    the total: {NOT_SEEN}")
            continue
        parts = sorted({t.amount for t in payment.totals if not payment.mixes(None, t.amount)})
        said.append(
            "    a total that holds only a part of a refund, or one that nobody named: "
            + (", ".join(rupees(each) for each in parts) if parts else "none in what was seen")
        )
        for one, other in combinations(payment.refunds.values(), 2):
            beside = _side_by_side(one, other, payment.looks)
            word = {True: "yes", False: f"{NOT_SEEN}, one had ended before", None: CANNOT_SAY}
            said.append(f"    {one.name} and {other.name} open side by side: {word[beside]}")
            only_one = [
                (each.is_after(one), each.is_after(other))
                for each in payment.totals
                if len(mixes := payment.mixes(None, each.amount)) == 1
                and len(mixes[0] & {one.name, other.name}) == 1
            ]
            sure = sum(all(each) for each in only_one)
            unclear = sum(False not in each for each in only_one) - sure
            said.append(
                "    a total with only one of these two, after both were made: "
                + (f"seen {sure} times" if sure else NOT_SEEN)
                + (f". Of {unclear} more it {CANNOT_SAY}: too close in time" if unclear else "")
            )
        failed = [each for each in payment.refunds.values() if "failed" in each.states]
        said.append(
            _after_failures(payment, failed)
            if failed
            else f"    the total after a failed refund: {NOT_SEEN}, none failed"
        )
    return said


def _apart(time: _Time, failed_at: datetime) -> str:
    """How far from the failure. From after it only if the question itself left after it."""
    after = time.is_after(failed_at)
    seconds = abs(int(((time.low if after else time.at) - failed_at).total_seconds()))
    text = f"{seconds // 60}:{seconds % 60:02}"
    if after is None:
        return f"{text} from the failure, which was first {CANNOT_SAY}"
    return f"{text} {'after' if after else 'before'} the failure"


def _own_answers(verified: list[Line], payment: str, clock: _Clock) -> list[_Total]:
    """The answers to the product's own questions that it stored. Each `verify` kept all of them
    again, and once for each purchase of the payment; here each counts once."""
    found = {
        (word["heard_at"], word["redacted_copy"].get("event"), total)
        for result in verified
        for row in result["purchases"]
        for each in row.get("refunds", [])
        if each["id"] == payment
        for word in each["words"]
        if word["asked_by_us"]
        and isinstance(
            total := word["redacted_copy"]["payload"]["payment"].get("amount_refunded"), int
        )
    }
    return [
        _Total(clock.own_round(datetime.fromisoformat(at)), "own question", total)
        for at, _, total in sorted(found, key=str)
    ]


def _about_failed(payments: list[_Payment], verified: list[Line], clock: _Clock) -> list[str]:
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
        + (f"at most {clock.apart.total_seconds():.1f} s apart" if clock.is_known else NOT_SEEN)
    )
    for payment, refund in failures:
        said.append(f"  Payment {payment.name}, refund {refund.name} of {rupees(refund.amount)}")
        if refund.failed_at is None:
            said.append(f"    when it failed: {NOT_SEEN}, no event refund.failed. So before and")
            said.append(f"    after {CANNOT_SAY}")
            continue
        said.append(f"    failed at {refund.failed_at:%H:%M:%S} UTC, says the event")
        for look in payment.looks:
            total = ", then ".join(
                rupees(each.amount) for each in (look.totals if look.changed else look.totals[:1])
            )
            listed = [f"{name} {state}" for name, (state, _) in sorted((look.listed or {}).items())]
            said.append(
                f"    {look.time.at:%H:%M:%S} UTC  look '{look.moment}', "
                f"{_apart(look.time, refund.failed_at)}: total {total or NOT_SEEN}, "
                f"list: {', '.join(listed) or ('empty' if look.listed == {} else NOT_SEEN)}. "
                + _agree(look)
            )
        own = _own_answers(verified, payment.name, clock)
        for each in own:
            said.append(
                f"    {each.time.at:%H:%M:%S} UTC (clock of this computer)  ReclaimRail's own "
                f"question began, {_apart(each.time, refund.failed_at)}: total "
                f"{rupees(each.amount)}, {payment.made_of(each)}"
            )
        if not own:
            said.append(
                f"    ReclaimRail's own questions: {NOT_SEEN}"
                + ("" if verified else ", run 'verify' first")
                + ". An answer that told it nothing new is not stored"
            )
        answered = [*(each for look in payment.looks for each in look.totals), *own]
        after = [each for each in answered if each.time.is_after(refund.failed_at)]
        close = sum(each.time.is_after(refund.failed_at) is None for each in answered)
        mixes = [payment.mixes(each, each.amount) for each in after]
        higher = [
            each.time.low - refund.failed_at
            for each, found in zip(after, mixes, strict=True)
            if found and all(refund.name in mix for mix in found)
        ]
        lower = sum(bool(found) and all(refund.name not in mix for mix in found) for found in mixes)
        unclear = len(after) - len(higher) - lower
        said.append(
            "    an answer that was asked for after the failure and still holds this refund "
            "(T-174): "
            + (
                f"{len(higher)} of {len(after)}, the last one at least "
                f"{int(max(higher).total_seconds())} s after it"
                if higher
                else f"{NOT_SEEN} in {len(after)} answers. That does not say that it never happens"
            )
            + (f". What {unclear} of them hold {CANNOT_SAY}" if unclear else "")
            + (f". Whether {close} more were asked for after it {CANNOT_SAY}" if close else "")
        )
        late = [
            look
            for look in payment.looks
            if look.totals and look.time.low - refund.failed_at > MAY_BE_OLD
        ]
        said.append(
            "    a look more than 5 minutes after the failure (T-173): "
            + (
                f"yes, the last total was {rupees(late[-1].totals[-1].amount)}"
                + (". It changed while we asked" if late[-1].changed else "")
                if late
                else NOT_SEEN
            )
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
    lines = _with_questions(lines)
    clock = _Clock(lines)
    payments = _payments(lines, clock)
    old = sum(line["what"] == "answer" and "look" not in line for line in lines)
    said = [
        f"Evidence: {kinds[0]}. {len(events)} events with a right signature, {refused} refused.",
        "The copies are redacted, so they are no signed originals.",
        *_about_links(lines),
        *_about_refunds(payments),
        *_about_failed(payments, verified, clock),
        *(
            [f"{old} answers do not name their look, so their lists and totals cannot be compared"]
            if old
            else []
        ),
    ]
    return [f"{kinds[0]} | {line}" for line in said]
