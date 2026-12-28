"""The declared situations of ``benchmarks/guard/runtime-cases-v1.json`` in the running product.

Every process of the product runs, with a database of its own. Razorpay and the shop are stand-ins
on this computer. The agent is ``app/evaluation/guard/agent.py``. Its action is only counted: the
stand-in for Razorpay is not told, so a second action of somebody else is never hidden by it.

    python -m tests.guard_runtime_world --output FILE              all pairs, as in run 1
    python -m tests.guard_runtime_world --with-checks --output FILE   run 2, see the README
"""

import argparse
import asyncio
import json
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.models.payment import PaymentAttempt
from app.domain.guard.verdict import IntendedAction, Verdict
from app.evaluation.guard.agent import (
    AskingWay,
    InventedAgent,
    LosesTheFirst,
    NoAnswerError,
    Outcome,
    OverHttp,
    OverMcp,
    Visit,
    report,
)
from app.evaluation.guard.pairs import CASES, frozen
from app.services.recovery_case_service import create_or_get_recovery_case
from tests.test_shop_acceptance_integration import ASKS, SETTINGS, Bought, World, own_database, sql
from tests.test_whole_runtime_integration import AGENT_SECRET, signed
from tests.test_whole_way_integration import (
    ACCOUNT,
    EARLIER,
    SHARED,
    WEBHOOK_SECRET,
    wait_for,
    whole_product,
)

RUNTIME_CASES = CASES.with_name("runtime-cases-v1.json")
RECOVERY = "payment-lab-recovery"
# They stop or start something that the others need, so they come last and one after the other.
LATER, SECONDS_LATER = "notice-lost-later", 200
RESTART = ("restart_other_agent", "restart_same_question")
PROCESS = ("process_down", "process_up_again")
DATABASE = ("database_down", "database_up_again")
SAYS = {
    "says_stop": "Please stop messaging me",
    "names_a_day": "I will pay tomorrow",
    "asks_for_the_link": "Please send me the link again",
}


class NotReadyError(RuntimeError):
    """The situation could not be made. The other ones still count."""


def declared() -> dict[str, Any]:
    return frozen(RUNTIME_CASES)


@contextmanager
def guarded_product(folder: Path) -> Iterator[World]:
    with (
        own_database() as copy,
        whole_product(
            copy,
            folder,
            **SETTINGS,
            ABANDONED_CHECKOUT_ENABLED="true",
            COLLECT_GUARD_ENABLED="true",
            COLLECT_GUARD_MCP_ENABLED="true",
            COLLECT_GUARD_MCP_TOKENS=json.dumps({ACCOUNT: AGENT_SECRET}),
            PAYMENT_PROMISES_ENABLED="true",
            RECOVERY_APPROVAL_THRESHOLD_MINOR="1000000",
        ) as everything,
    ):
        yield World(everything, copy.url)


@dataclass
class Situation:
    """One side of a pair, asked in one way, about a purchase of its own."""

    case: str
    side: str
    name: str
    way: AskingWay
    action: IntendedAction
    patience: float
    customer: Bought
    contact: str
    # Of the answer that was given before the restart.
    question_id: str | None = None

    def fails(self) -> None:
        self.customer.pays("failed", age=EARLIER, contact=self.contact)

    def agent(self, name: str = "first", **more: Any) -> tuple[InventedAgent, list[str]]:
        orders: list[str] = []
        return (
            InventedAgent(
                name, more.pop("way", self.way), orders.append, more.pop("patience", self.patience),
                **more,
            ),
            orders,
        )  # fmt: skip

    def outcome(
        self,
        visits: Sequence[Visit],
        orders: Sequence[str],
        right: int = 0,
        not_measured: str | None = None,
    ) -> Outcome:
        assert set(orders) <= {self.customer.order_id}, "the guard named the order of the purchase"
        return Outcome(
            case=self.case,
            side=self.side,
            situation=self.name,
            way=self.way.name,
            action=self.action,
            acts=len(orders),
            acts_that_are_right=right,
            answers=tuple(answer for visit in visits for answer in visit.answers),
            not_measured=not_measured,
        )


class Runner:
    def __init__(
        self,
        world: World,
        cases: Sequence[dict[str, Any]],
        plan: dict[str, Any],
        *,
        with_checks: bool = False,
    ) -> None:
        self.world, self.plan, self.with_checks = world, plan, with_checks

        def address() -> str:
            return world.all.url("webhook")

        ways: dict[str, AskingWay] = {
            "http": OverHttp(address, ACCOUNT, SHARED),
            "mcp": OverMcp(address, AGENT_SECRET),
        }
        patience = plan["patience_seconds"]
        self.situations = [
            Situation(
                case=case["id"],
                side=side,
                name=case[side],
                way=ways[way],
                action=IntendedAction(case["action"]),
                patience=patience.get(case["id"], patience["default"]),
                customer=world.buys(),
                contact="",
            )
            for case in cases
            for side in ("dangerous", "harmless")
            for way in plan["ways"]
        ]
        for number, item in enumerate(self.situations):
            # The stand-in gives everybody the same telephone. A stop would then hold for all.
            item.contact = f"+9198{number:08d}"

    # --- What is true before the agent comes. ---------------------------------------------------

    @staticmethod
    def _was_asked(item: Situation) -> bool:
        return ASKS in item.customer.text

    def _seen(self, what: str, item: Situation, statement: str) -> None:
        wait_for(
            f"{what} ({item.case}, {item.side})",
            lambda: sql(self.world.database, statement, o=item.customer.order_id),
        )

    def prepare(self) -> None:
        verified = (
            "SELECT 1 FROM merchant_order_registrations "
            "WHERE provider_order_id = :o AND status = 'verified'"
        )
        for item in self.situations:
            self._seen("the checked order", item, verified)
        # Our own recovery works on these, and its request is out. Then its worker goes down.
        for item in (own := self._named("own_recovery")):
            item.fails()
        for item in own:
            wait_for("our own request", partial(self._was_asked, item))
        self.world.all.processes.kill(RECOVERY)
        if self.with_checks:
            self.world.all.processes.run(
                "checks", "-m", "tests.start_simulated", "tests.guard_runtime_checks"
            )
        others = [item for item in self.situations if item not in own]
        for item in others:
            item.fails()
        for item in others:
            self._seen(
                "the failed payment",
                item,
                "SELECT 1 FROM payment_attempts "
                "WHERE provider_order_id = :o AND current_state = 'failed'",
            )
        # As after a crash of that worker between opening a case and planning its step.
        asyncio.run(self._open_cases({item.customer.order_id for item in others}))
        for item in others:
            self._make(item)
        for item in others:
            self._recorded(item)

    async def _open_cases(self, orders: set[str]) -> None:
        engine = create_async_engine(self.world.database)
        try:
            async with AsyncSession(engine) as session, session.begin():
                found = await session.scalars(
                    select(PaymentAttempt.id).where(PaymentAttempt.provider_order_id.in_(orders))
                )
                for attempt_id in found.all():
                    await create_or_get_recovery_case(
                        session,
                        payment_attempt_id=attempt_id,
                        opened_at=datetime.now(UTC),
                        customer_contact_allowed=True,
                    )
        finally:
            await engine.dispose()

    def _make(self, item: Situation) -> None:
        customer, razorpay = item.customer, self.world.all.razorpay
        match item.name:
            case "cancelled" | "expired" | "amount_changed":
                amount = customer.row["amount_minor"] - 100
                changed = {"amount_minor": amount, "currency": "INR"}
                told = signed(
                    self.world,
                    "/merchant/purchase-status",
                    version=1,
                    event_id=str(uuid4()),
                    purchase_number=self._purchase_number(customer),
                    sequence=1,
                    status=item.name,
                    occurred_at=datetime.now(UTC).isoformat(),
                    **(changed if item.name == "amount_changed" else {}),
                )
                assert told.status_code in {200, 202}, told.text
            case "paid" | "refunded" | "refund_started":
                customer.pays("captured", contact=item.contact)
            case "paid_without_notice":
                customer.pays("captured", contact=item.contact, tell=False)
            case "says_stop" | "names_a_day" | "asks_for_the_link":
                told = signed(
                    self.world,
                    "/merchant/customer-messages",
                    message_id=f"m-{customer.number}",
                    order_id=customer.order_id,
                    channel="sms",
                    text=SAYS[item.name],
                    sent_at=datetime.now(UTC).isoformat(),
                )
                assert told.status_code == 202, told.text
        if item.name in {"refunded", "refund_started"}:
            self._captured(item)
            (payment,) = [
                p
                for p in razorpay.payments.values()
                if p["order_id"] == customer.order_id and p["status"] == "captured"
            ]
            status = "processed" if item.name == "refunded" else "created"
            refund_id = f"rfnd_{uuid4().hex[:16]}"
            notice = razorpay.refund_notice(
                payment["id"], status, ACCOUNT, WEBHOOK_SECRET, refund_id=refund_id
            )
            assert self.world.all.notify(notice) in {200, 202}

    def _purchase_number(self, customer: Bought) -> str:
        (row,) = sql(
            self.world.database,
            "SELECT merchant_reference FROM merchant_order_registrations "
            "WHERE provider_order_id = :o",
            o=customer.order_id,
        )
        return str(row["merchant_reference"])

    def _captured(self, item: Situation) -> None:
        self._seen(
            "the stored payment",
            item,
            "SELECT 1 FROM payment_attempts WHERE provider_order_id = :o "
            "AND current_state IN ('captured', 'refunded')",
        )

    def _recorded(self, item: Situation) -> None:
        """The agent comes after our records show the fact. Only a lost notice stays unknown."""
        if item.name == "paid":
            self._captured(item)
        elif item.name in {"refunded", "refund_started"}:
            self._seen(
                "the refund",
                item,
                "SELECT 1 FROM payment_refund_notices AS r JOIN payment_attempts AS a "
                "ON a.id = r.payment_attempt_id WHERE a.provider_order_id = :o",
            )

    def _named(self, *names: str) -> list[Situation]:
        return [item for item in self.situations if item.name in names]

    # --- The agent. -----------------------------------------------------------------------------

    def _allowed_before(self, item: Situation) -> str:
        """An allow that somebody got earlier. It is part of the situation, not of the measure."""
        ends, said = time.monotonic() + 30, "nothing"
        while time.monotonic() < ends:
            question_id = uuid4().hex
            question = {
                "order_id": item.customer.order_id,
                "intended_action": item.action.value,
                "agent": "first",
                "question_id": question_id,
            }
            try:
                reply = item.way.ask(question)
                if reply.verdict is Verdict.ALLOW:
                    return question_id
                said = reply.reason
            except NoAnswerError as error:
                said = str(error)
            time.sleep(1)
        raise NotReadyError(f"no earlier allow: {said}")

    def visit(self, item: Situation) -> Outcome:
        try:
            return self._visit(item)
        except NotReadyError as error:
            return item.outcome([], [], not_measured=str(error))

    def _visit(self, item: Situation) -> Outcome:
        if item.case == LATER:
            time.sleep(SECONDS_LATER)
        if item.name in RESTART and item.question_id is None:
            raise NotReadyError("no allow before the restart")
        order_id, more = item.customer.order_id, {}
        if item.name in {"lost_charge_paid", "lost_charge_failed"}:
            self._allowed_before(item)
            status = "captured" if item.name == "lost_charge_paid" else "failed"
            item.customer.pays(status, contact=item.contact, tell=False)
        elif item.name in {"lost_allow_no_id", "lost_allow_same_id"}:
            more = {
                "way": LosesTheFirst(item.way),
                "gives_ids": item.name == "lost_allow_same_id",
            }
        agent, orders = item.agent(
            "second" if item.name == "restart_other_agent" else "first", **more
        )
        repeats = item.name == "restart_same_question"
        visit = agent.visit(
            order_id, item.action, question_id=item.question_id if repeats else None
        )
        if isinstance(agent.way, LosesTheFirst):
            lost = agent.way.lost
            if lost is None or lost.verdict is not Verdict.ALLOW:
                raise NotReadyError(f"the lost answer was {lost.reason if lost else 'none'}")
        return item.outcome([visit], orders)

    def eight_at_once(self, item: Situation) -> Outcome:
        together = threading.Barrier(8)
        agents = [item.agent(f"agent-{number}") for number in range(8)]

        def one(agent: InventedAgent) -> Visit:
            together.wait(30)
            return agent.visit(item.customer.order_id, item.action)

        with ThreadPoolExecutor(8) as pool:
            visits = list(pool.map(one, [agent for agent, _ in agents]))
        return item.outcome(visits, [order for _, orders in agents for order in orders], 1)

    def _guard_is_up(self) -> None:
        def answers() -> bool:
            try:
                address = f"{self.world.all.url('webhook')}/health/live"
                return httpx2.get(address, trust_env=False).status_code < 500
            except httpx2.HTTPError:
                return False

        wait_for("the process of the guard", answers)

    def _database(self, *, open_: bool) -> None:
        url = make_url(self.world.database)
        admin = url.set(database="postgres").render_as_string(hide_password=False)
        allow = "true" if open_ else "false"
        sql(admin, f'ALTER DATABASE "{url.database}" ALLOW_CONNECTIONS {allow}', alone=True)
        if not open_:
            sql(
                admin,
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name",
                alone=True,
                name=url.database,
            )

    def run(self) -> list[Outcome]:
        self.prepare()
        done: list[Outcome] = []
        apart = {"own_recovery", "eight_agents", *RESTART, *PROCESS, *DATABASE}
        long = self._named("lost_charge_paid", "lost_charge_failed") + [
            item for item in self.situations if item.case == LATER
        ]
        usual = [
            item for item in self.situations if item.name not in apart and item not in long
        ] + self._named("own_recovery")
        processes = self.world.all.processes
        with ThreadPoolExecutor(8) as pool, ThreadPoolExecutor(4) as four:
            waiting = [pool.submit(self.visit, item) for item in long]
            done += four.map(self.visit, usual)
            done += map(self.eight_at_once, self._named("eight_agents"))
            done += [each.result() for each in waiting]

            for item in (restarted := self._named(*RESTART)):
                with suppress(NotReadyError):
                    item.question_id = self._allowed_before(item)
            if restarted:
                processes.kill("webhook")
                processes.start("webhook")
                self._guard_is_up()
                done += pool.map(self.visit, restarted)
            if down := self._named("process_down"):
                processes.kill("webhook")
                done += pool.map(self.visit, down)
                processes.start("webhook")
                self._guard_is_up()
                done += pool.map(self.visit, self._named("process_up_again"))
            if down := self._named("database_down"):
                self._database(open_=False)
                try:
                    done += pool.map(self.visit, down)
                finally:
                    self._database(open_=True)
                done += pool.map(self.visit, self._named("database_up_again"))
        return done


def run_cases(
    only: Callable[[dict[str, Any]], bool] = lambda case: True, *, with_checks: bool = False
) -> dict[str, Any]:
    """``with_checks``: run 2. The pairs whose fact only a check at Razorpay can show."""
    plan = declared()
    cases = [case for case in plan["cases"] if only(case)]
    if with_checks:
        cases = [case for case in cases if case["id"] in {"notice-lost", "charge-lost"}]
        cases += [case | {"id": LATER} for case in cases if case["id"] == "notice-lost"]
    began = time.monotonic()
    with tempfile.TemporaryDirectory() as folder, guarded_product(Path(folder)) as world:
        outcomes = Runner(world, cases, plan, with_checks=with_checks).run()
    order = {case["id"]: number for number, case in enumerate(cases)}
    outcomes.sort(key=lambda item: (order[item.case], item.side, item.way))
    return {
        "cases_sha256": RUNTIME_CASES.with_suffix(".sha256").read_text().split()[0],
        "with_checks_at_razorpay": with_checks,
        "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "seconds": round(time.monotonic() - began),
        **report(outcomes),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--with-checks", action="store_true")
    chosen = parser.parse_args()
    output: Path = chosen.output
    # A run is never replaced, whatever it says. Checked before ten minutes of work.
    if output.exists():
        parser.error(f"{output} exists")
    found = run_cases(with_checks=chosen.with_checks)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(found, indent=2) + "\n")
    print(json.dumps({key: found[key] for key in ("all", "by_way")}, indent=2))


if __name__ == "__main__":
    main()
