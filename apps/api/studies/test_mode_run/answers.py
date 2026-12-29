"""What the kept copies say about the open questions T-137 and T-135. It reads files only.

What nobody saw is "NOT SEEN" and never "no". It draws no conclusion for the product: whether a rule
changes is decided by the owner.
"""

from collections import defaultdict
from collections.abc import Iterator
from itertools import combinations
from typing import Any

from studies.test_mode_run.look import rupees
from studies.test_mode_run.redaction import REMOVED

NOT_SEEN = "NOT SEEN"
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


def _sums(amounts: list[int]) -> set[int]:
    return {sum(some) for size in range(len(amounts) + 1) for some in combinations(amounts, size)}


def _about_refunds(lines: list[Line]) -> list[str]:
    """T-135: how the returned total of a payment moves while refunds are made, done or fail."""
    refunds: dict[str, dict[str, tuple[int, list[str]]]] = defaultdict(dict)
    for _, refund in _entities(lines, "refund"):
        amount, states = refunds[refund["payment_id"]].setdefault(
            refund["id"], (refund["amount"], [])
        )
        if str(refund.get("status")) not in states:
            states.append(str(refund.get("status")))
    said = ["T-135. How does the returned total of a payment move?"]
    if not refunds:
        return [*said, f"  {NOT_SEEN}: no refund in this evidence"]
    for payment, known in sorted(refunds.items()):
        said.append(f"  Payment {payment}")
        for name, (amount, states) in known.items():
            said.append(f"    refund {name} of {rupees(amount)}: {', then '.join(states)}")
        totals: list[tuple[str, int]] = []
        # Of one event sent to product and shop, one copy is enough.
        for line, each in _entities(lines, "payment"):
            total = each.get("amount_refunded")
            if each["id"] != payment or not isinstance(total, int):
                continue
            if line["what"] == "event":
                if line["to"] != "product":
                    continue
                source = f"event {line['redacted_copy']['event']}"
            else:
                source = f"answer, {line.get('moment') or 'no moment given'}"
            totals.append((source, total))
            said.append(f"    {line['at'][11:23]} UTC  {source}: {rupees(total)}")
        if not totals:
            said.append(f"    the total: {NOT_SEEN}")
            continue
        whole = _sums([amount for amount, _ in known.values()])
        parts = sorted({total for _, total in totals if total not in whole})
        said.append(
            "    a total that holds only a part of a refund, or one that nobody named: "
            + (", ".join(rupees(each) for each in parts) if parts else "none in what was seen")
        )
        failed = {name for name, (_, states) in known.items() if "failed" in states}
        if not failed:
            said.append(f"    the total after a failed refund: {NOT_SEEN}, none failed")
            continue
        last = totals[-1][1]
        kept = _sums([amount for name, (amount, _) in known.items() if name not in failed])
        said.append(
            f"    the last total, {rupees(last)}, "
            + ("can be explained without" if last in kept else "still contains")
            + " the refund that failed"
        )
    return said


def answers(lines: list[Line]) -> list[str]:
    kinds = sorted({line["kind"] for line in lines})
    if not kinds:
        return ["There is no evidence yet"]
    if len(kinds) > 1:
        return ["STOP: this folder mixes simulated and Test Mode evidence. It proves nothing"]
    refused = sum(line["what"] == "refused" for line in lines)
    events = [line for line in lines if line["what"] == "event"]
    said = [
        f"Evidence: {kinds[0]}. {len(events)} events with a right signature, {refused} refused.",
        "The copies are redacted, so they are no signed originals.",
        *_about_links(lines),
        *_about_refunds(lines),
    ]
    return [f"{kinds[0]} | {line}" for line in said]
