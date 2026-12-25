"""Four proposals against late approvals (F-32, priority 5, DEC-165). Development purchases only.

    python -m studies.approval_options.study declare
    python -m studies.approval_options.study run --folder FOLDER
    python -m studies.approval_options.study collect --folder FOLDER
    python -m studies.approval_options.study check

It lives outside ``app``. The product runs unchanged; only the person on duty, and the rule that
decides which question reaches this person, are different. Every approval still goes through the
product's own check of the facts and policy, and every message through its fresh payment check.
"""

import argparse
import asyncio
import inspect
import json
import os
import sys
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median, stdev
from typing import Any, Final, cast
from uuid import UUID, uuid4

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models.recovery import RecoveryAction, RecoveryApproval, RecoveryCase
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    RecoveryApprovalDecisionDisposition,
    RecoveryApprovalStateError,
    _load_current_approval_state,
    decide_recovery_approval,
)
from app.simulation.approaches import DoNothing
from app.simulation.assumptions import DEFAULT_ASSUMPTIONS
from app.simulation.breakdown import HIGH_AMOUNT_MINOR, by_purchase, failure_is_uncertain
from app.simulation.database import SimulationDatabases
from app.simulation.experiments import CAUTION, CLASSIFICATION, LOCKED_SEEDS
from app.simulation.purchases import PurchaseSet, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.resumable import code_version, only_one, order_free, pack, unpack, write_whole
from app.simulation.runner import digest, no_network
from app.simulation.scoring import score_cases
from app.simulation.secondary import AfterPayment, bootstrap, messages_after_payment
from app.simulation.world import World, moment

HERE: Final = Path(__file__).parent
SEEDS: Final = dict(CLASSIFICATION.seeds)
NOTHING: Final = "do nothing"
TODAY: Final = "today"
EARLY: Final = "A. review during the wait"
SMALL: Final = "B. no question for small amounts"
LARGE_FIRST: Final = "C. large amounts first"
AGAIN: Final = "D. ask again after no answer"
FREE: Final = "a person with time"
BUSY: Final = "a busy person"
MINUTES_BETWEEN_ANSWERS: Final = 30
HOLD_MINUTES: Final = 24 * 60
T_10_SETS: Final = 2.262157

DECLARATION: Final[Mapping[str, Any]] = {
    "name": "approval-options",
    "label": "Development only. Simulation. Known purchases. No product policy changes.",
    "requirement": "priority 5; F-32; proposals 1, 2, 5 and 6 of 'Why approvals come too late'",
    "baseline": "Option B as in the product today: 24 hours after an unclear failure, then a "
    "person, one reminder, AI off.",
    "options": {
        EARLY: "As soon as a purchase waits only because of an unclear failure, a person may look "
        "at it, once. Nothing is executed. When the 24 hours are over and the product asks, the "
        "early answer counts only if every stored fact is the same. Otherwise the question is "
        "asked as today.",
        SMALL: "When the 24 hours are over and the only reason for the question is the unclear "
        "failure of an amount below Rs 10,000, no person is asked. Large amounts are asked.",
        LARGE_FIRST: "The person works through large amounts with a clear failure first, then "
        "other large amounts, then the rest. The number and times of the answers do not change.",
        AGAIN: "When nobody answered for 24 hours the approval expires, as today. Then the product "
        "reads the payments again, plans again and asks a new question, at most once.",
    },
    "same_in_all": [
        "the 24-hour wait and every other hold, limit and permission",
        "the product's check of facts and policy when an approval is given",
        "the fresh read of the link and all known orders before every message",
        "purchases, customers, outage and named luck",
    ],
    "conditions": {
        FREE: "The person of all earlier runs: answers 5 to 40 minutes after a question, 9 to 21 "
        "h, any number at once. No question ever expires, so D cannot differ and is not played.",
        BUSY: "An assumption, low on purpose: one answer every 30 minutes from 9 to 21 h, so 24 a "
        "day, oldest question first. Early looks take the same places. Questions can expire.",
    },
    "hypotheses": [
        "A: up to 8 of 360 late approvals and the wait after the hold can be saved. More work, "
        "because purchases are looked at that solve themselves. Money: small gain or none.",
        "B: person work falls by most of 434 questions. Sales rise a little, because nobody waits "
        "for the morning. It reaches nobody who left during the 24 hours. Risk: more double "
        "payments, because no person looks.",
        "C: no effect while the person has time. With a busy person it gains on large amounts and "
        "loses on small ones.",
        "D: small gain with a busy person, because two days later most customers have left. It "
        "also adds questions.",
        "None of them reaches the 337 customers who leave during the 24 hours.",
    ],
    "sets": SEEDS,
    "runs": "(today, A, B, C) x person with time; (today, A, B, C, D) x busy person; do nothing; "
    "ten sets each; every run once. No option, value or set is added after the first run.",
    "safety": [
        "no message without permission",
        "no broken product rule",
        "no link less than 24 hours after an unclear first failure",
        "no more double payments caused by recovery than today in the same condition",
        "no message after a payment that was known or could have been read, and not more in all",
        "no purchase with more than two messages",
        "no early answer used after a fact changed",
    ],
    "gain": "Better only if safe, above today in total, in at least 7 of 10 sets with at most 2 "
    "below, and still above without its three largest gains. Otherwise 'no proven gain'. For B "
    "the saved work is reported beside it and is no gain in money unless the rule says so.",
    "stop": "A broken product rule or a message without permission ends the study. The runs made "
    "so far are kept and reported.",
    "limits": [
        "The customer's patience, the late success after an unclear failure and the busy person "
        "are assumptions. Money compares options inside the simulation. It is no forecast.",
        "A simulated person approves everything that is still allowed. What a real person would "
        "notice and refuse is not measured, so B looks cheaper in risk than it may be.",
        "Known purchases explain. They do not prove that an option is better.",
        "AI is off in all runs. Its contribution here is zero by construction.",
    ],
}


@dataclass(frozen=True, slots=True)
class Ask:
    approval_id: UUID
    version: int
    case_id: UUID
    payment_id: str
    reasons: tuple[str, ...]
    high: bool
    facts: Mapping[str, object]
    asked_at: float
    expired: bool

    @property
    def rank(self) -> tuple[int, float]:
        clear = "uncertain_failure" not in self.reasons
        return (0 if self.high and clear else 1 if self.high else 2), self.asked_at


def _without_action(facts: Mapping[str, object]) -> dict[str, object]:
    """An early look has no action yet. Everything about case, purchase and payments stays."""
    return {name: value for name, value in facts.items() if not name.startswith("action.")}


class Studied(ReclaimRail):
    """The product as it is. Only who answers which question, and when, is different."""

    def __init__(self, *args: Any, option: str, busy: bool, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.option, self.busy = option, busy
        self.events: list[dict[str, Any]] = []
        self._first_seen: dict[UUID, float] = {}
        self._served: dict[UUID, str] = {}
        self._looked: dict[UUID, dict[str, object]] = {}
        self._changed: set[UUID] = set()
        self._again: set[UUID] = set()
        self._last_tick = 0.0

    def _note(self, now: float, what: str, payment_id: str, **more: Any) -> None:
        self.events.append({"at": round(now, 2), "what": what, "payment": payment_id, **more})

    def _person_is_ready(self, question: UUID, payment_id: str, kind: str, now: float) -> bool:
        # Approvals are answered below, before the parent does everything else.
        return kind != "approval" and super()._person_is_ready(question, payment_id, kind, now)

    async def _person_answers(self, now: float) -> None:
        asks = await self._asks(now)
        for ask in asks:
            if ask.approval_id not in self._first_seen:
                self._first_seen[ask.approval_id] = now
                self._note(now, "asked", ask.payment_id, high=ask.high, reasons=[*ask.reasons])
        open_asks = []
        for ask in asks:
            if ask.expired:
                await self._expire(ask, now)
            elif self._answered_without_a_person(ask, now):
                await self._decide(ask, now)
            else:
                open_asks.append(ask)
        looks = await self._cases_to_look_at(now) if self.option == EARLY else []
        await self._work(open_asks, looks, now)
        self._last_tick = now
        await super()._person_answers(now)

    async def _asks(self, now: float) -> list[Ask]:
        async with self._sessions() as session:
            found = await session.scalars(
                select(RecoveryApproval).where(RecoveryApproval.status == "pending")
            )
            return [
                Ask(
                    approval_id=item.id,
                    version=item.version,
                    case_id=item.recovery_case_id,
                    payment_id=await self._payment(session, item.recovery_case_id),
                    reasons=tuple(cast(list[str], item.request_context["reason_codes"])),
                    high=item.amount_minor >= HIGH_AMOUNT_MINOR,
                    facts=item.approved_facts or {},
                    asked_at=(item.requested_at - moment(0)).total_seconds() / 60,
                    expired=moment(now) >= item.expires_at,
                )
                for item in found
            ]

    def _answered_without_a_person(self, ask: Ask, now: float) -> bool:
        if self.option == SMALL:
            return ask.reasons == ("uncertain_failure",)
        early = self._looked.get(ask.case_id)
        if early is None or ask.approval_id in self._changed:
            return False
        if early == _without_action(ask.facts):
            self._note(now, "early_answer_used", ask.payment_id)
            return True
        self._changed.add(ask.approval_id)
        self._note(now, "early_answer_dropped", ask.payment_id)
        return False

    async def _cases_to_look_at(self, now: float) -> list[tuple[UUID, str, dict[str, object]]]:
        """Purchases that wait for nothing but the end of the 24 hours, not yet looked at."""
        found = []
        async with self._sessions() as session:
            waiting = (
                await session.scalars(
                    select(RecoveryCase).where(
                        RecoveryCase.status == "waiting",
                        RecoveryCase.customer_contact_allowed.is_(True),
                        RecoveryCase.id.not_in([*self._looked]),
                    )
                )
            ).all()
            for case in waiting:
                # What would be asked later. It is never added to the database.
                action = RecoveryAction(
                    id=uuid4(),
                    recovery_case_id=case.id,
                    action_type="create_payment_link",
                    proposal_reason="early look",
                    amount_minor=case.amount_minor,
                    currency=case.currency,
                    channel="sms",
                )
                with session.no_autoflush:
                    facts, _, guardrails, _ = await _load_current_approval_state(
                        session, action=action, recovery_case=case, evaluated_at=moment(now)
                    )
                if guardrails == ("uncertain_failure_hold",):
                    payment_id = await self._payment(session, case.id)
                    found.append((case.id, payment_id, _without_action(facts)))
            await session.rollback()
        return found

    async def _work(
        self, asks: list[Ask], looks: list[tuple[UUID, str, dict[str, object]]], now: float
    ) -> None:
        for case_id, *_ in looks:
            self._first_seen.setdefault(case_id, now)
        for item in self._next_in_line(asks, looks, now):
            if isinstance(item, Ask):
                self._shop().person_works(
                    item.payment_id, "approval", self.assumptions.approval_minutes
                )
                waited = round(now - self._first_seen[item.approval_id], 2)
                self._note(now, "answered", item.payment_id, minutes=waited, high=item.high)
                if await self._decide(item, now):
                    self._served[item.approval_id] = item.payment_id
            else:
                case_id, payment_id, facts = item
                self._shop().person_works(
                    payment_id, "early_look", self.assumptions.approval_minutes
                )
                self._looked[case_id] = facts
                self._note(now, "early_look", payment_id)

    def _next_in_line(
        self, asks: list[Ask], looks: list[tuple[UUID, str, dict[str, object]]], now: float
    ) -> list[Any]:
        if self.busy:
            if self.option == LARGE_FIRST:
                return sorted(asks, key=lambda ask: ask.rank)[: self._places(now)]
            by_age = [(ask.asked_at, 0, ask) for ask in asks]
            line = [*by_age, *((self._first_seen[look[0]], 1, look) for look in looks)]
            return [item for *_, item in sorted(line, key=lambda x: x[:2])][: self._places(now)]
        if self.option == LARGE_FIRST:
            # The same moments as today, each given to the most valuable question that waits.
            known = {ask.approval_id: ask.payment_id for ask in asks} | self._served
            moments = sum(
                self._is_due(question, payment, now) for question, payment in known.items()
            )
            return sorted(asks, key=lambda ask: ask.rank)[: max(0, moments - len(self._served))]
        due: list[Any] = [ask for ask in asks if self._is_due(ask.approval_id, ask.payment_id, now)]
        return due + [look for look in looks if self._is_due(look[0], look[1], now)]

    def _is_due(self, question: UUID, payment_id: str, now: float) -> bool:
        """The luck of all earlier runs: 5 to 40 minutes, then only in working hours."""
        return ReclaimRail._person_is_ready(self, question, payment_id, "approval", now)

    def _places(self, now: float) -> int:
        """Half hours that began since the last look, inside working hours."""
        opens, closes = (hour * 60 for hour in self.assumptions.working_hours)
        first = int(self._last_tick // MINUTES_BETWEEN_ANSWERS) + 1
        last = int(now // MINUTES_BETWEEN_ANSWERS)
        return sum(
            opens <= place * MINUTES_BETWEEN_ANSWERS % 1440 < closes
            for place in range(first, last + 1)
        )

    async def _decide(self, ask: Ask, now: float) -> bool:
        """False when the question stays open, because a temporary rule is against it now."""
        try:
            async with self._sessions.begin() as session:
                done = await decide_recovery_approval(
                    session,
                    approval_id=ask.approval_id,
                    decision=RecoveryApprovalDecision.APPROVE,
                    reviewer_id="simulated-person",
                    reason="Simulated approval",
                    expected_version=ask.version,
                    decided_at=moment(now),
                )
            if done.disposition is not RecoveryApprovalDecisionDisposition.DECIDED:
                self._note(now, done.disposition.value, ask.payment_id)
        except (RecoveryApprovalConflictError, RecoveryApprovalStateError):
            return False
        return True

    async def _expire(self, ask: Ask, now: float) -> None:
        """The product ends an approval that is too old as soon as anybody touches it."""
        await self._decide(ask, now)
        if self.option != AGAIN or ask.case_id in self._again:
            return
        self._again.add(ask.case_id)
        async with self._sessions.begin() as session:
            case = await session.get_one(RecoveryCase, ask.case_id, with_for_update=True)
            if case.close_reason != "approval_expired_without_execution":
                return
            # Planned again from the start: fresh payment check, policy, new facts, new question.
            case.status, case.closed_at, case.close_reason = "waiting", None, None
            case.next_action_at, case.updated_at = moment(now), moment(now)
            case.version += 1
        self._note(now, "asked_again", ask.payment_id)


def purchases_of(seed: str) -> PurchaseSet:
    if seed in LOCKED_SEEDS or seed not in SEEDS:
        raise ValueError(f"Not one of the ten known development sets: {seed}")
    return build_purchases(seed, SEEDS[seed])


async def play(condition: str, option: str, purchases: PurchaseSet, server: str) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    problems: list[str] = []
    with no_network():
        if option == NOTHING:
            log = await World(purchases).run(DoNothing())
        else:
            rule = CLASSIFICATION.candidate(CAUTION)
            async with SimulationDatabases(server).ready() as databases, databases.engine() as db:
                product = Studied(
                    db,
                    purchases.seed,
                    option=option,
                    busy=condition == BUSY,
                    hold_hours=rule.settings["hold_hours"],
                    settle_minutes=rule.settings["settle_minutes"],
                    reminder=bool(rule.settings["reminder"]),
                    failure_policy=rule.failure_policy,
                )
                log = await World(purchases).run(product)
                events, problems = product.events, product.problems
    errors = [entry["error"] for entry in log if entry["what"] == "approach_error"]
    return {
        "condition": condition,
        "option": option,
        "seed": purchases.seed,
        "log": log,
        "log_sha256": digest(log),
        "outcome_sha256": order_free(log),
        "events": events,
        "problems": [*problems, *errors],
    }


# ---- saved runs --------------------------------------------------------------------------------

Task = tuple[str, str, str]


def tasks() -> list[Task]:
    arms = [(FREE, option) for option in (NOTHING, TODAY, EARLY, SMALL, LARGE_FIRST)]
    arms += [(BUSY, option) for option in (TODAY, EARLY, SMALL, LARGE_FIRST, AGAIN)]
    return [(condition, option, seed) for seed in SEEDS for condition, option in arms]


def declaration() -> dict[str, Any]:
    content: dict[str, Any] = json.loads(json.dumps(DECLARATION))
    return content | {"declaration_sha256": digest(content)}


def version() -> dict[str, str]:
    saved = json.loads((HERE / "declared.json").read_text("utf-8"))
    if saved != declaration():
        raise SystemExit("This is not what was declared")
    parts = (Ask, _without_action, Studied, purchases_of, play)
    return dict(code_version()) | {
        "declaration_sha256": str(saved["declaration_sha256"]),
        "study_sha256": digest([inspect.getsource(part) for part in parts]),
    }


def load(folder: Path, task: Task) -> dict[str, Any] | None:
    path = folder / f"{digest(task)[:16]}.json.gz"
    if not path.exists():
        return None
    saved: dict[str, Any] = unpack(path)
    if saved["version"] != version() or digest(saved["log"]) != saved["log_sha256"]:
        raise SystemExit(f"{path.name} is damaged or was made with other code")
    return saved


def play_and_save(task: Task, folder: Path, server: str) -> bool:
    condition, option, seed = task
    done = asyncio.run(play(condition, option, purchases_of(seed), server))
    write_whole(folder / f"{digest(task)[:16]}.json.gz", pack(done | {"version": version()}))
    forbidden = any(e["what"] == "message_sent" and not e["allowed"] for e in done["log"])
    return bool(forbidden or any("rule broken" in item for item in done["problems"]))


def run(folder: Path, processes: int) -> None:
    server = get_settings().database_url
    if server is None:
        raise SystemExit("Set RECLAIMRAIL_DATABASE_URL")
    with only_one(folder), ProcessPoolExecutor(processes, max_tasks_per_child=1) as pool:
        todo = [task for task in tasks() if load(folder, task) is None]
        waiting = {
            pool.submit(play_and_save, task, folder, server.get_secret_value()): task
            for task in todo
        }
        for number, done in enumerate(as_completed(waiting), 1):
            print(number, "of", len(todo), *waiting[done], done.exception() or "ok", flush=True)
            if not done.exception() and done.result():
                pool.shutdown(cancel_futures=True)
                raise SystemExit("Stopped: a safety rule was broken")


# ---- results -----------------------------------------------------------------------------------


def numbers(item: Mapping[str, Any]) -> dict[str, float]:
    purchases, log = purchases_of(item["seed"]), item["log"]
    cases, entries = score_cases(purchases, log), by_purchase(log)
    late = messages_after_payment(purchases, log)
    opens, closes = DEFAULT_ASSUMPTIONS.working_hours

    def add(name: str) -> int:
        return sum(getattr(case, name) for case in cases)

    def count(what: str) -> int:
        return sum(event["what"] == what for event in item["events"])

    held = [
        p
        for p in purchases.purchases
        if failure_is_uncertain(p, CLASSIFICATION.candidate(CAUTION).vague)
    ]
    too_early = needless = 0
    for purchase in held:
        mine, failed_at = entries[purchase.checkout.number], purchase.checkout.failed_at
        links = [entry["at"] for entry in mine if entry["what"] == "link_created"]
        # A small tolerance for the rounding of saved times.
        too_early += bool(links) and links[0] < failed_at + HOLD_MINUTES - 0.05
        paid = any(
            e["what"] == "payment_succeeded" and e["at"] < failed_at + HOLD_MINUTES for e in mine
        )
        needless += not paid and purchase.checkout.contact_allowed
    minutes = [e["minutes"] for e in item["events"] if e["what"] == "answered"]
    paid_by_link = sum(case.sold_by_link for case in cases)
    return {
        "net_minor": add("net_minor"),
        "kept_minor": add("kept_minor"),
        "paid": add("paid"),
        "paid_through_our_link": paid_by_link,
        "paid_without_our_link": add("paid") - paid_by_link,
        "left_before_our_first_message": add("lost_while_waiting"),
        "double_payments_from_recovery": add("double_payments_from_recovery"),
        "double_payments": add("double_payments"),
        "messages": add("messages"),
        "messages_without_permission": add("messages_without_permission"),
        "messages_after_payment": add("messages_after_payment"),
        "messages_after_payment_avoidable": sum(
            entry.group is not AfterPayment.UNOBSERVABLE for entry in late
        ),
        "messages_at_night": sum(
            e["what"] == "message_sent" and not opens * 60 <= e["at"] % 1440 < closes * 60
            for e in log
        ),
        "customers_with_more_than_two_messages": sum(case.messages > 2 for case in cases),
        "customers_annoyed": sum(e["what"] == "customer_annoyed" for e in log),
        "complaints": sum(e["what"] == "customer_complained" for e in log),
        "purchases_held": len(held),
        # Nothing arrived during the 24 hours, so the wait only cost time.
        "held_and_still_unpaid_after_the_wait": needless,
        "links_before_the_wait_was_over": too_early,
        "questions": count("asked"),
        "questions_expired": count("expired"),
        "questions_withdrawn": count("invalidated"),
        "asked_again": count("asked_again"),
        "early_looks": count("early_look"),
        "early_answers_used": count("early_answer_used"),
        "early_answers_dropped": count("early_answer_dropped"),
        "answers_by_a_person": len(minutes),
        "person_tasks": add("person_tasks"),
        "person_minutes": round(add("person_cost_minor") / 500),
        "problems": len(item["problems"]),
    }


def paired(values: Sequence[float]) -> dict[str, Any]:
    middle, half = mean(values), T_10_SETS * stdev(values) / len(values) ** 0.5
    return {
        "by_set": list(values),
        "total": sum(values),
        "average": round(middle),
        "t_95": [round(middle - half), round(middle + half)],
        "bootstrap_95": list(bootstrap(values)),
        "sets_better": sum(value > 0 for value in values),
        "sets_worse": sum(value < 0 for value in values),
    }


def against(mine: Mapping[str, Any], other: Mapping[str, Any]) -> dict[str, Any]:
    """The same purchases with the same luck, one by one."""
    by_set, gains, won, lost, large = [], [], 0, 0, 0
    for seed in SEEDS:
        purchases = purchases_of(seed)
        pairs = list(
            zip(
                score_cases(purchases, mine[seed]["log"]),
                score_cases(purchases, other[seed]["log"]),
                strict=True,
            )
        )
        differences = [a.net_minor - b.net_minor for a, b in pairs]
        by_set.append(sum(differences))
        gains += differences
        won += sum(a.paid and not b.paid for a, b in pairs)
        lost += sum(b.paid and not a.paid for a, b in pairs)
        large += sum(
            a.net_minor - b.net_minor for a, b in pairs if a.amount_minor >= HIGH_AMOUNT_MINOR
        )
    return paired(by_set) | {
        "sales_won": won,
        "sales_lost": lost,
        "from_large_amounts_minor": large,
        "without_three_largest_gains_minor": sum(sorted(gains)[:-3]),
    }


def judge(mine: Mapping[str, float], today: Mapping[str, float], gap: Any) -> dict[str, Any]:
    broken = [
        name
        for name in (
            "messages_without_permission",
            "problems",
            "links_before_the_wait_was_over",
            "messages_after_payment_avoidable",
            "customers_with_more_than_two_messages",
        )
        if mine[name]
    ]
    broken += [
        f"more {name}"
        for name in ("double_payments_from_recovery", "messages_after_payment")
        if mine[name] > today[name]
    ]
    proven = (
        gap["total"] > 0
        and gap["sets_better"] >= 7
        and gap["sets_worse"] <= 2
        and gap["without_three_largest_gains_minor"] > 0
    )
    return {
        "not_safe_because": broken,
        "verdict": "not safe" if broken else "better" if proven else "no proven gain",
    }


def results(saved: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    arms: dict[tuple[str, str], dict[str, Any]] = {}
    for item in saved:
        arms.setdefault((item["condition"], item["option"]), {})[item["seed"]] = item
    totals: dict[tuple[str, str], dict[str, float]] = {}
    for arm, sets in arms.items():
        per_set = [numbers(sets[seed]) for seed in SEEDS]
        totals[arm] = {name: sum(one[name] for one in per_set) for name in per_set[0]}
        minutes = [
            e["minutes"] for s in SEEDS for e in sets[s]["events"] if e["what"] == "answered"
        ]
        if minutes:
            totals[arm]["median_minutes_until_an_answer"] = round(median(minutes))
    nothing = arms[FREE, NOTHING]
    found: dict[str, Any] = {
        "label": DECLARATION["label"],
        "declaration_sha256": declaration()["declaration_sha256"],
        "conditions": {},
    }
    for arm, sets in arms.items():
        condition, option = arm
        entry: dict[str, Any] = {"totals": totals[arm]}
        if option != NOTHING:
            entry["against_doing_nothing"] = against(sets, nothing)
        if option not in {NOTHING, TODAY}:
            entry["against_today"] = against(sets, arms[condition, TODAY])
            entry |= judge(totals[arm], totals[condition, TODAY], entry["against_today"])
        found["conditions"].setdefault(condition, {})[option] = entry
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("declare", "run", "collect", "check"))
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--processes", type=int, default=4)
    arguments = parser.parse_args()
    if arguments.command == "declare":
        with (HERE / "declared.json").open("x", encoding="utf-8") as file:
            file.write(json.dumps(declaration(), indent=1) + "\n")
        print(declaration()["declaration_sha256"])
    elif arguments.command == "run":
        run(arguments.folder, arguments.processes)
    elif arguments.command == "check":
        saved = json.loads((HERE / "results.json").read_text("utf-8"))
        if saved != json.loads(json.dumps(results(unpack(HERE / "logs.json.gz")["runs"]))):
            sys.exit("The saved results do not follow from the logs")
        print(f"OK: {len(tasks())} runs rebuilt")
    else:
        runs = [load(arguments.folder, task) for task in tasks()]
        if None in runs or (HERE / "results.json").exists():
            sys.exit("Runs are missing, or results exist already. They are never overwritten.")
        write_whole(HERE / "logs.json.gz", pack({"version": version(), "runs": runs}))
        text = json.dumps(results([item for item in runs if item]), indent=1, sort_keys=True)
        (HERE / "results.json").write_text(text + os.linesep, encoding="utf-8")
        print("saved")


if __name__ == "__main__":
    main()
