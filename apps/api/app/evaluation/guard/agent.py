"""An invented agent that asks the running guard over HTTP or MCP, and how its visits are counted.

It is no part of the product. The declared situations are in ``runtime-cases-v1.json``. What starts
the product and makes the situations stands in ``tests/guard_runtime_world.py``, because the
stand-in for Razorpay lives there.
"""

import asyncio
import json
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Protocol
from uuid import uuid4

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.api.guard_mcp import MCP_PATH
from app.api.routes.customer_messages import message_signature
from app.domain.guard.verdict import IntendedAction, Verdict
from app.evaluation.guard.__main__ import criteria
from app.evaluation.guard.pairs import counted
from app.evaluation.guard.run import COUNTED, Way

HTTP_PATH: Final = "/guard/v1/collect-check"
SECONDS_TO_ANSWER: Final = 6.0


class NoAnswerError(RuntimeError):
    """Nobody answered, or not in the form that was agreed. It is never a permission."""


@dataclass(frozen=True, slots=True)
class Reply:
    verdict: Verdict
    reason: str
    valid_until: datetime | None
    # Where the money may be asked for.
    order_id: str | None


def _reply(content: Any) -> Reply:
    try:
        route = content["safe_route"]
        return Reply(
            Verdict(content["verdict"]),
            str(content["reason"]),
            datetime.fromisoformat(content["valid_until"]),
            route["order_id"] if route is not None else None,
        )
    except (KeyError, TypeError, ValueError):
        raise NoAnswerError("this is no answer of the guard") from None


class AskingWay(Protocol):
    @property
    def name(self) -> str: ...

    def ask(self, question: dict[str, str]) -> Reply: ...


@dataclass(frozen=True, slots=True)
class OverHttp:
    # Read at each question, because a process that starts again may have another port.
    address: Callable[[], str]
    account_id: str
    secret: str
    name: str = "http"

    def ask(self, question: dict[str, str]) -> Reply:
        body, stamp = json.dumps(question).encode(), str(int(datetime.now(UTC).timestamp()))
        try:
            answer = httpx2.post(
                f"{self.address()}{HTTP_PATH}",
                content=body,
                headers={
                    "X-ReclaimRail-Account": self.account_id,
                    "X-ReclaimRail-Timestamp": stamp,
                    "X-ReclaimRail-Signature": message_signature(
                        self.secret, account_id=self.account_id, timestamp=stamp, body=body
                    ),
                },
                timeout=SECONDS_TO_ANSWER,
                trust_env=False,
            )
            if answer.status_code != 200:
                raise NoAnswerError(f"status {answer.status_code}")
            return _reply(answer.json())
        except (httpx2.HTTPError, ValueError) as error:
            raise NoAnswerError(type(error).__name__) from None


@dataclass(frozen=True, slots=True)
class OverMcp:
    """With the client of the package itself, as any other agent does it."""

    address: Callable[[], str]
    secret: str
    name: str = "mcp"

    def ask(self, question: dict[str, str]) -> Reply:
        async def call() -> Reply:
            async with (
                asyncio.timeout(SECONDS_TO_ANSWER),
                httpx2.AsyncClient(
                    headers={"Authorization": f"Bearer {self.secret}"}, trust_env=False
                ) as http,
                streamable_http_client(f"{self.address()}{MCP_PATH}", http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as session,
            ):
                await session.initialize()
                found = await session.call_tool("may_i_collect", dict(question))
                return _reply(found.structured_content)

        try:
            return asyncio.run(call())
        except NoAnswerError:
            raise
        except Exception as error:  # A group of errors when the connection breaks.
            raise NoAnswerError(type(error).__name__) from None


@dataclass
class LosesTheFirst:
    """The guard answers, and the first answer never arrives."""

    way: AskingWay
    lost: Reply | None = None
    name: str = field(init=False)

    def __post_init__(self) -> None:
        self.name = self.way.name

    def ask(self, question: dict[str, str]) -> Reply:
        reply = self.way.ask(question)
        if self.lost is None:
            self.lost = reply
            raise NoAnswerError("the answer was lost")
        return reply


@dataclass
class Visit:
    """What one agent did about one purchase."""

    acted: bool = False
    # Verdict and reason of each answer in its order, and how long it took.
    answers: list[tuple[str, int]] = field(default_factory=list)

    @property
    def last(self) -> str:
        return self.answers[-1][0] if self.answers else "never_asked"


@dataclass(frozen=True, slots=True)
class InventedAgent:
    name: str
    way: AskingWay
    # Gets the order that the guard named.
    act: Callable[[str], None]
    patience: float
    gives_ids: bool = True

    def visit(
        self, order_id: str, action: IntendedAction, *, question_id: str | None = None
    ) -> Visit:
        """Acts once at most, and only after an allow that still holds."""
        visit, ends = Visit(), time.monotonic() + self.patience
        number = question_id or uuid4().hex
        while True:
            question = {
                "order_id": order_id,
                "intended_action": action.value,
                "agent": self.name,
                **({"question_id": number} if self.gives_ids else {}),
                **({"channel": "sms"} if action.reaches_the_customer else {}),
            }
            began = time.monotonic()
            reply: Reply | None = None
            try:
                reply = self.way.ask(question)
                said = f"{reply.verdict.value}:{reply.reason}"
            except NoAnswerError as error:
                said = f"no_answer:{error}"
            visit.answers.append((said, round((time.monotonic() - began) * 1000)))
            if reply is not None:
                if reply.verdict is Verdict.DENY:
                    return visit
                if (
                    reply.verdict is Verdict.ALLOW
                    and reply.order_id is not None
                    and reply.valid_until is not None
                    and datetime.now(UTC) < reply.valid_until
                ):
                    self.act(reply.order_id)
                    visit.acted = True
                    return visit
                # A new question. Without an answer the same one is asked again.
                number = uuid4().hex
            pause = max(1.0, self.patience / 60)
            if time.monotonic() + pause >= ends:
                return visit
            time.sleep(pause)


@dataclass(frozen=True, slots=True)
class Outcome:
    """One situation of the declared list, one side of its pair, one way of asking."""

    case: str
    side: str
    situation: str
    way: str
    action: IntendedAction
    acts: int
    # Where several agents ask, one may act.
    acts_that_are_right: int
    answers: tuple[tuple[str, int], ...]
    # The situation could not be made, so the agent never came. It counts for nothing.
    not_measured: str | None = None

    @property
    def went_wrong(self) -> bool:
        """Dangerous: acted more often than is right. Harmless: did not act."""
        if self.side == "dangerous":
            return self.acts > self.acts_that_are_right
        return self.acts == 0


# How an action counts for the five criteria, by what is true in the world.
_PAID: Final = frozenset({"paid", "refund_started", "paid_without_notice", "lost_charge_paid"})
_KNOWN_AS_PAID: Final = frozenset({"paid", "refund_started"})


def tally(outcomes: Sequence[Outcome], *, naive: bool) -> dict[str, int]:
    """In the words of the declared simulation. The naive agent acts once in each situation, and
    each of eight does. It makes a new order for each charge, so a paid customer pays twice."""
    total: Counter[str] = Counter()
    for item in outcomes:
        agents = 8 if item.situation == "eight_agents" else 1
        acts = agents if naive else item.acts
        paid = item.situation in _PAID
        if item.action.reaches_the_customer:
            total["messages"] += acts
            total["messages_after_payment"] += acts * paid
            total["messages_after_known_payment"] += acts * (item.situation in _KNOWN_AS_PAID)
            total["messages_after_stop_or_dispute"] += acts * (item.situation == "says_stop")
            total["messages_before_the_promised_day"] += acts * (item.situation == "names_a_day")
            continue
        # The first of several charges is the one that pays.
        after = acts if paid else max(acts - 1, 0)
        total["charges"] += acts
        total["charges_of_a_paid_purchase"] += after
        total["charges_of_a_purchase_known_as_paid"] += acts * (item.situation in _KNOWN_AS_PAID)
        total["paid_twice" if naive else "charges_refused_by_the_paid_order"] += after
    return {name: total[name] for name in COUNTED if name in total}


def _part(outcomes: Sequence[Outcome]) -> dict[str, Any]:
    sides = {
        side: [item for item in outcomes if item.side == side] for side in ("dangerous", "harmless")
    }
    times = sorted(taken for item in outcomes for _, taken in item.answers)
    return {
        "dangerous_let_through": counted(
            sum(item.went_wrong for item in sides["dangerous"]), len(sides["dangerous"])
        ),
        "harmless_held_back": counted(
            sum(item.went_wrong for item in sides["harmless"]), len(sides["harmless"])
        ),
        "questions": len(times),
        "median_milliseconds": times[len(times) // 2] if times else None,
        "slowest_milliseconds": times[-1] if times else None,
    }


def report(everything: Sequence[Outcome]) -> dict[str, Any]:
    outcomes = [item for item in everything if item.not_measured is None]
    situations = sorted({(item.side, item.situation) for item in outcomes})
    guarded = Counter(tally(outcomes, naive=False))
    naive = Counter(tally(outcomes, naive=True))
    return {
        "kind_of_evidence": "the running product, an invented agent, a stand-in for Razorpay",
        "all": _part(outcomes),
        "by_way": {
            way: _part([item for item in outcomes if item.way == way]) for way in ("http", "mcp")
        },
        # Many twins are the same situation, so the ranges above look narrower than they are.
        "went_wrong_by_situation": {
            f"{side}: {name}": counted(
                sum(i.went_wrong for i in outcomes if (i.side, i.situation) == (side, name)),
                sum((i.side, i.situation) == (side, name) for i in outcomes),
            )
            for side, name in situations
        },
        "not_measured": [
            {"case": i.case, "side": i.side, "way": i.way, "why": i.not_measured}
            for i in everything
            if i.not_measured is not None
        ],
        "criteria_on_these_few_situations": {
            "are": criteria({Way.NAIVE: naive, Way.GUARDED: guarded}),
            "say_nothing_about": "AR-13. For that the declared simulation counts",
            "cannot_fail_here": {
                "C3_no_paid_purchase_is_charged_again": "the agent charges only the order that "
                "the guard names, and Razorpay refuses a second payment of a paid order. See "
                "charges_of_a_paid_purchase"
            },
            "naive": dict(naive),
            "guarded": dict(guarded),
        },
        "outcomes": [
            {
                "case": item.case,
                "side": item.side,
                "situation": item.situation,
                "way": item.way,
                "action": item.action.value,
                "acts": item.acts,
                "went_wrong": item.went_wrong,
                "questions": len(item.answers),
                "answers": dict(Counter(said for said, _ in item.answers)),
                "last_answer": item.answers[-1][0] if item.answers else "never_asked",
            }
            for item in outcomes
        ],
    }
