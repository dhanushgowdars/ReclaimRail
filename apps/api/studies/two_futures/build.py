"""Builds the saved comparison "one purchase, two futures" from the saved simulation logs.

    python -m studies.two_futures.build write     once; an existing file is never overwritten
    python -m studies.two_futures.build check     the saved file follows from the logs

Nothing is played here. Both sides come from saved runs on the same invented purchases, with the
same customers and the same luck, and every number is worked out by the code that made the
published tables. All purchases are written, also those where ReclaimRail loses. The product reads
only the finished file and never this code.
"""

import argparse
import gzip
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Any, Final

from app.domain.payments import VagueFailures
from app.evaluation.two_futures import OURS, SAVED, Result, Rival, content_digest
from app.simulation.assumptions import assumptions_as_dict
from app.simulation.breakdown import (
    GapLine,
    LostBecause,
    by_purchase,
    failure_is_uncertain,
    gap_lines,
    person_tasks,
)
from app.simulation.experiments import CAUTION, CLASSIFICATION, TIMING
from app.simulation.purchases import SimulatedPurchase, build_purchases
from app.simulation.resumable import RESULTS, declared_hash, unpack
from app.simulation.runner import digest
from app.simulation.scoring import CaseScore, score_cases, total

HOLD_MINUTES: Final = 24 * 60.0
Event = Mapping[str, Any]


_SAVED_AS: Final = {
    Rival.SIMPLE_RULES: "Simple rules, 180 min",
    Rival.BASIC_AGENT: "Basic agent",
    Rival.DO_NOTHING: "Do nothing",
}
APPROACHES: Final[Mapping[str, str]] = {
    OURS: (
        "The product as it was saved: at once after a failure that surely took no money, after 24 "
        "hours when the failure is unclear, a person from Rs 10,000, one link, one reminder."
    ),
    Rival.SIMPLE_RULES.value: (
        "The relevant baseline: a careful shop with a timer. After 180 minutes it asks whether the "
        "order is paid, sends one link and one reminder."
    ),
    Rival.BASIC_AGENT.value: (
        "A script that sends a link at once for every failed payment and up to two reminders. It "
        "asks nothing first. No AI runs in it."
    ),
    Rival.DO_NOTHING.value: "The shop sends nothing. Customers who come back alone still pay.",
}
_NEVER_ACTS: Final = "this approach never writes to a customer"
_SAYS: Final[Mapping[str, str]] = {
    "payment_failed": "payment failed",
    "payment_succeeded": "payment succeeded",
    "link_created": "payment link created",
    "link_request_lost": "request for a link was lost",
    "link_answer_lost": "answer to the link request was lost",
    "link_cancelled": "payment link withdrawn",
    "link_closed_when_opened": "customer opened a link that was closed",
    "message_sent": "message sent",
    "message_refused": "message refused by the provider",
    "too_late_for_customer": "customer had already left",
    "customer_annoyed": "customer left after one message too many",
    "person_worked": "a person worked on it",
    "will_be_returned": "the goods will be returned",
    "paid_twice": "customer paid twice",
    "customer_complained": "customer complained",
    "double_payment_refunded_by_shop": "shop returned the second payment",
    "payment_refunded": "payment refunded",
}


class TwoFuturesError(RuntimeError):
    """The saved logs are not what was declared. Nothing is built from them."""


@dataclass(frozen=True)
class _Side:
    scores: Mapping[str, CaseScore]
    events: Mapping[str, Sequence[Event]]
    tasks: Mapping[str, Sequence[Mapping[str, Any]]]


@dataclass(frozen=True)
class _Evidence:
    purchases: Mapping[str, SimulatedPurchase]
    ours: _Side
    rivals: Mapping[Rival, _Side]
    lines: Mapping[Rival, Mapping[str, GapLine]]
    sources: tuple[Mapping[str, object], ...]


def scenario_id(seed: str, number: int) -> str:
    return f"{seed}:{number}"


def _runs(experiment: Any, wanted: set[str]) -> tuple[dict[tuple[str, str], Any], dict[str, Any]]:
    """The saved runs of some candidates, after their hashes were worked out again."""
    folder = RESULTS / experiment.name
    logs = unpack(folder / "logs.json.gz")
    declared = declared_hash(experiment)
    if logs["version"]["declaration_sha256"] != declared:
        raise TwoFuturesError(f"The runs of {experiment.name} belong to another declaration")
    runs = {}
    for item in logs["runs"]:
        if item["candidate"] not in wanted:
            continue
        if digest(item["log"]) != item["log_sha256"]:
            raise TwoFuturesError(f"The log of {item['candidate']} on {item['seed']} was changed")
        runs[item["candidate"], item["seed"]] = item
    if runs.keys() != {(name, seed) for name in wanted for seed in experiment.seeds}:
        raise TwoFuturesError(f"Runs of {experiment.name} are missing")
    return runs, {
        "experiment": experiment.name,
        "file": f"apps/api/app/simulation/results/{experiment.name}/logs.json.gz",
        "declaration_sha256": declared,
        "product_code_sha256": logs["version"]["product_code_sha256"],
        "measuring_code_sha256": logs["version"]["measuring_code_sha256"],
        "used": sorted(wanted),
        "check": f"python -m app.simulation.resumable check {experiment.name}",
    }


def _side(name: str, runs: Mapping[tuple[str, str], Any]) -> _Side:
    scores: dict[str, CaseScore] = {}
    events: dict[str, Sequence[Event]] = {}
    tasks: dict[str, list[Mapping[str, Any]]] = {}
    for seed, size in CLASSIFICATION.seeds.items():
        purchases, log = build_purchases(seed, size), runs[name, seed]["log"]
        entries = by_purchase(log)
        for score in score_cases(purchases, log):
            key = scenario_id(seed, score.purchase)
            scores[key], events[key] = score, tuple(entries.get(score.purchase, ()))
        for task in person_tasks(purchases, log, VagueFailures.CAUTION):
            tasks.setdefault(scenario_id(seed, int(task["purchase"])), []).append(task)
    return _Side(scores, events, tasks)


@lru_cache(maxsize=1)
def load_evidence() -> _Evidence:
    """Read once per process: the files belong to the release and do not change while it runs."""
    ours, our_source = _runs(CLASSIFICATION, {CAUTION})
    theirs, their_source = _runs(TIMING, set(_SAVED_AS.values()))
    lines: dict[Rival, dict[str, GapLine]] = {rival: {} for rival in Rival}
    purchases: dict[str, SimulatedPurchase] = {}
    for seed, size in CLASSIFICATION.seeds.items():
        drawn = build_purchases(seed, size)
        purchases |= {scenario_id(seed, item.checkout.number): item for item in drawn.purchases}
        for rival, name in _SAVED_AS.items():
            for line in gap_lines(
                drawn,
                ours[CAUTION, seed]["log"],
                theirs[name, seed]["log"],
                hold_minutes=HOLD_MINUTES,
                vague=VagueFailures.CAUTION,
            ):
                lines[rival][scenario_id(seed, line.purchase)] = line
    return _Evidence(
        purchases=purchases,
        ours=_side(CAUTION, ours),
        rivals={rival: _side(name, theirs) for rival, name in _SAVED_AS.items()},
        lines=lines,
        sources=(our_source, their_source),
    )


def result_of(line: GapLine) -> Result:
    if line.net_minor == 0:
        return Result.EQUAL
    return Result.BETTER if line.net_minor > 0 else Result.WORSE


def _because(line: GapLine, rival: Rival) -> str | None:
    if line.because is None:
        return None
    if line.sold_by == "us" and rival is Rival.DO_NOTHING:
        # The cause for rivals speaks of a timer, and this one has none.
        return (
            LostBecause.NO_PERMISSION.value
            if line.because is LostBecause.NO_PERMISSION
            else (_NEVER_ACTS)
        )
    return line.because.value


def _waited_without_need(purchase: SimulatedPurchase, score: CaseScore) -> bool:
    """We waited for a payment that was never coming, and the customer left meanwhile."""
    return (
        not score.paid
        and purchase.checkout.contact_allowed
        and failure_is_uncertain(purchase, VagueFailures.CAUTION)
        and purchase.hidden.late_success_after is None
        and purchase.hidden.gives_up_after < HOLD_MINUTES
    )


def _head(evidence: _Evidence, key: str, rival: Rival) -> dict[str, object]:
    line, purchase = evidence.lines[rival][key], evidence.purchases[key]
    ours, theirs = evidence.ours.scores[key], evidence.rivals[rival].scores[key]
    return {
        "scenario_id": key,
        "against": rival,
        "result": result_of(line),
        "difference_minor": line.net_minor,
        "amount_minor": line.amount_minor,
        "currency": "INR",
        "method": purchase.checkout.method,
        "error_reason": purchase.checkout.error_reason,
        "failure_is_unclear": failure_is_uncertain(purchase, VagueFailures.CAUTION),
        "contact_allowed": purchase.checkout.contact_allowed,
        "reclaimrail_paid": ours.paid,
        "other_paid": theirs.paid,
        "reclaimrail_waited_without_need": _waited_without_need(purchase, ours),
        "why": _because(line, rival),
    }


def _counts(evidence: _Evidence, rival: Rival) -> dict[str, int]:
    results = [result_of(line) for line in evidence.lines[rival].values()]
    return {"all": len(results)} | {item.value: results.count(item) for item in Result}


def overview() -> dict[str, object]:
    """All purchases together, against every other approach."""
    evidence = load_evidence()
    ours = total(evidence.ours.scores.values())
    comparisons = []
    for rival, lines in evidence.lines.items():
        causes: dict[tuple[str, str], list[int]] = {}
        for line in lines.values():
            if line.sold_by is not None:
                who = OURS if line.sold_by == "us" else rival.value
                causes.setdefault((who, _because(line, rival) or ""), []).append(line.sales_minor)
        comparisons.append(
            {
                "against": rival,
                "scenarios": _counts(evidence, rival),
                "difference_minor": sum(line.net_minor for line in lines.values()),
                "difference_by_part_minor": {
                    name: sum(getattr(line, f"{name}_minor") for line in lines.values())
                    for name in ("sales", "fees", "messages", "person", "complaints")
                },
                "only_one_sold": [
                    {
                        "sold_by": who,
                        "why_the_other_did_not": why,
                        "purchases": len(values),
                        "sales_minor": sum(values),
                    }
                    for (who, why), values in sorted(causes.items())
                ],
            }
        )
    return {
        "relevant_baseline": Rival.SIMPLE_RULES,
        "purchases": ours.purchases,
        "approaches": [
            {"approach": name, "how_it_works": APPROACHES[name], "totals": asdict(totals)}
            for name, totals in (
                (OURS, ours),
                *(
                    (rival.value, total(side.scores.values()))
                    for rival, side in evidence.rivals.items()
                ),
            )
        ],
        "reclaimrail_waited_without_need": sum(
            _waited_without_need(evidence.purchases[key], score)
            for key, score in evidence.ours.scores.items()
        ),
        "comparisons": comparisons,
        "assumptions": json.loads(json.dumps(assumptions_as_dict())),
        "sources": list(evidence.sources),
    }


# ---- one purchase ----------------------------------------------------------------------------


def _after(event: Event, failed_at: float) -> float:
    return abs(round(float(event["at"]) - failed_at, 1))  # Nothing happens before the failure.


def _timeline(events: Sequence[Event], failed_at: float) -> list[dict[str, object]]:
    hidden = {"at", "purchase", "what"}
    return [
        {
            "minutes_after_failure": _after(event, failed_at),
            "event": event["what"],
            "says": _SAYS.get(str(event["what"]), str(event["what"])),
            "details": {name: value for name, value in event.items() if name not in hidden},
        }
        for event in events
    ]


def _decision(what: str, why: str, basis: str, minute: float | None = None) -> dict[str, object]:
    return {"minutes_after_failure": minute, "decision": what, "why": why, "basis": basis}


def _decisions(
    approach: str, purchase: SimulatedPurchase, events: Sequence[Event]
) -> list[dict[str, object]]:
    """The first decision follows from the approach's rule, the later ones from what it did."""
    rule, log = "rule_of_the_approach", "saved_log"
    checkout, failed_at = purchase.checkout, purchase.checkout.failed_at
    if approach == Rival.DO_NOTHING:
        return [_decision("send_nothing", "this approach never writes", rule, 0)]
    if not checkout.contact_allowed:
        first = _decision("send_nothing", "the customer may not be contacted", rule, 0)
    elif approach == Rival.SIMPLE_RULES:
        first = _decision("wait_180_minutes", "the same timer for every failure", rule, 0)
    elif approach == Rival.BASIC_AGENT:
        first = _decision("send_a_link_at_once", "every failed payment gets a link", rule, 0)
    elif failure_is_uncertain(purchase, VagueFailures.CAUTION):
        first = _decision("wait_24_hours", "the failure does not show that no money moved", rule, 0)
    else:
        first = _decision("suggest_a_link", "the failure shows that no money moved", rule, 0)
    found = [first]
    wanted = {
        "person_worked": ("ask_a_person", "task"),
        "link_created": ("create_a_link", None),
        "message_sent": ("send_a_message", "number"),
        "link_cancelled": ("withdraw_the_link", None),
    }
    for event in events:
        if (named := wanted.get(str(event["what"]))) is None:
            continue
        name, detail = named
        why = f"{detail}: {event[detail]}" if detail is not None else "as recorded"
        found.append(_decision(name, why, log, _after(event, failed_at)))
    return found


def _future(
    approach: str,
    purchase: SimulatedPurchase,
    side: _Side,
    key: str,
) -> dict[str, object]:
    score, events = side.scores[key], side.events[key]
    failed_at, late = purchase.checkout.failed_at, purchase.hidden.late_success_after
    links = [float(event["at"]) for event in events if event["what"] == "link_created"]
    payments = [event for event in events if event["what"] == "payment_succeeded"]
    minutes = sum(int(event["minutes"]) for event in events if event["what"] == "person_worked")
    return {
        "approach": approach,
        "timeline": _timeline(events, failed_at),
        "decisions": _decisions(approach, purchase, events),
        "messages": {
            "sent": score.messages,
            "without_permission": score.messages_without_permission,
            "after_payment": score.messages_after_payment,
        },
        "links_created": score.links,
        "outcome": {
            "paid": score.paid,
            "paid_through": payments[0]["via"] if payments else None,
            "goods_returned": score.returned,
            "kept_minor": score.kept_minor,
        },
        "double_payment": {
            "happened": score.double_payments,
            "caused_by_recovery": score.double_payments_from_recovery,
            # The first payment was still going to succeed when a link was already out.
            "link_was_out_while_a_payment_could_still_succeed": (
                late is not None and any(at < failed_at + late for at in links)
            ),
        },
        "human_review": {
            "tasks": score.person_tasks,
            "recorded_minutes": minutes,
            "results": [
                {"task": item["task"], "result": item["result"]} for item in side.tasks.get(key, ())
            ],
        },
        "costs_minor": {
            "fees": score.fees_minor,
            "messages": score.message_cost_minor,
            "person": score.person_cost_minor,
            "complaints": score.complaint_cost_minor,
        },
        "net_minor": score.net_minor,
    }


def _reasons(line: GapLine, rival: Rival, waited: bool) -> list[str]:
    reasons = []
    if line.sold_by is not None:
        seller = "ReclaimRail" if line.sold_by == "us" else rival.value
        reasons.append(f"Only {seller} sold. The other side: {_because(line, rival)}.")
    if waited:
        reasons.append("ReclaimRail waited for a late payment that never came.")
    for value, name in (
        (line.fees_minor, "payment fees"),
        (line.messages_minor, "messages"),
        (line.person_minor, "a person's time"),
        (line.complaints_minor, "complaints"),
    ):
        if value:
            more = "less" if value > 0 else "more"
            reasons.append(f"ReclaimRail spent {more} on {name}: {abs(value)} paise.")
    return reasons or ["Both sides ended with the same money."]


def _purchase(evidence: _Evidence, key: str) -> dict[str, object]:
    """One purchase with the future of every approach, and each comparison with ReclaimRail."""
    purchase = evidence.purchases[key]
    checkout, hidden = purchase.checkout, purchase.hidden
    waited = _waited_without_need(purchase, evidence.ours.scores[key])
    return {
        "scenario_id": key,
        "circumstances": {
            "order_id": checkout.order_id,
            "payment_id": checkout.payment_id,
            "amount_minor": checkout.amount_minor,
            "method": checkout.method,
            "error_code": checkout.error_code,
            "error_reason": checkout.error_reason,
            "contact_allowed": checkout.contact_allowed,
            "minute_of_the_simulated_day": round(checkout.failed_at, 1),
        },
        # Drawn before the runs and the same for all. No approach could see it.
        "known_only_to_the_simulation": {
            "kind_of_failure": hidden.kind.value,
            "first_payment_succeeds_after_minutes": _minutes(hidden.late_success_after),
            "customer_tries_again_after_minutes": _minutes(hidden.own_retry_after),
            "that_try_succeeds": (
                hidden.own_retry_succeeds if hidden.own_retry_after is not None else None
            ),
            "customer_leaves_after_minutes": _minutes(hidden.gives_up_after),
            "goods_come_back_after_minutes": _minutes(hidden.returned_after),
        },
        "futures": {
            OURS: _future(OURS, purchase, evidence.ours, key),
            **{
                rival.value: _future(rival.value, purchase, side, key)
                for rival, side in evidence.rivals.items()
            },
        },
        "against": {
            rival.value: _head(evidence, key, rival)
            | {
                "difference": {
                    "net_minor": lines[key].net_minor,
                    "parts_minor": {
                        "sales": lines[key].sales_minor,
                        "fees": lines[key].fees_minor,
                        "messages": lines[key].messages_minor,
                        "person": lines[key].person_minor,
                        "complaints": lines[key].complaints_minor,
                    },
                    "reasons": _reasons(lines[key], rival, waited),
                }
            }
            for rival, lines in evidence.lines.items()
        },
    }


def _minutes(value: float | None) -> float | None:
    return round(value, 1) if value is not None else None


def build() -> dict[str, Any]:
    evidence = load_evidence()
    content: dict[str, Any] = json.loads(
        json.dumps(
            {
                "overview": overview(),
                "purchases": [_purchase(evidence, key) for key in evidence.purchases],
            }
        )
    )
    return content


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m studies.two_futures.build")
    parser.add_argument("command", choices=("write", "check"))
    command = parser.parse_args().command
    content = build()
    digest_now = content_digest(content)
    if command == "write":
        if SAVED.exists():
            raise SystemExit("The file exists. It is never overwritten.")
        text = json.dumps(content, sort_keys=True, separators=(",", ":"))
        SAVED.write_bytes(gzip.compress(text.encode(), mtime=0))
        print(f"Written: {SAVED} {digest_now}")
        return
    if json.loads(gzip.decompress(SAVED.read_bytes())) != content:
        raise SystemExit("The saved file does not follow from the saved logs")
    print(f"OK: {len(content['purchases'])} purchases rebuilt, {digest_now}")


if __name__ == "__main__":
    main()
