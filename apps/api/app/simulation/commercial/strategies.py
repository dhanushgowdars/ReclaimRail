"""The strategies that are compared. They differ only in what they choose.

Everything else is shared by all of them: the gate, the fresh check before each message, the
withdrawal of links, the handling of money taken twice and the reminder. So a difference in the
result is a difference of the choice.
"""

from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import product
from typing import Any, Final, Protocol

from app.domain.payments.diagnosis import AttemptDiagnosis, CauseStatus, FailedAttempt
from app.integrations.razorpay.error_catalog import diagnose_attempt
from app.simulation.commercial.guardrails import (
    MAX_MESSAGES,
    REMINDER_AFTER,
    Guard,
    next_open,
)
from app.simulation.commercial.purchases import DAY
from app.simulation.commercial.tools import (
    Answer,
    CommercialTools,
    Hint,
    PurchaseSeen,
    Route,
)
from app.simulation.luck import Luck
from app.simulation.tools import (
    AnswerLostError,
    ReferenceAlreadyUsedError,
    RequestRefusedError,
    ShopTools,
    Webhook,
)
from app.simulation.world import moment

LINK_LIFETIME: Final = 1440.0
LINK_TIME_LEFT: Final = 120.0
ASK_AGAIN: Final = 15.0
EVENING: Final = (19, 21)
LEFT_CHECKOUT: Final = "left_checkout"


class Timing(StrEnum):
    FIRST_ALLOWED = "first_allowed"
    EVENING = "evening"


@dataclass(frozen=True, slots=True)
class Option:
    """One way to act. `None` in its place means: leave the customer alone."""

    route: Route
    hint: Hint = Hint.NONE
    timing: Timing = Timing.FIRST_ALLOWED
    reminder: bool = True

    @property
    def key(self) -> str:
        return "/".join(
            (self.route, self.hint, self.timing, "reminder" if self.reminder else "once")
        )


NO_CONTACT: Final = "no_contact"
OPTIONS: Final = tuple(Option(*parts) for parts in product(Route, Hint, Timing, (True, False)))


def key_of(option: Option | None) -> str:
    return option.key if option else NO_CONTACT


def diagnoses_of(purchase: PurchaseSeen) -> tuple[AttemptDiagnosis, ...]:
    return tuple(
        diagnose_attempt(
            FailedAttempt(
                label=f"attempt {number}",
                failed_at=moment(item.changed_at),
                method=item.method,
                error_code=item.error_code,
                error_reason=item.error_reason,
                error_source=item.error_source,
                error_step=item.error_step,
            )
        )
        for number, item in enumerate(purchase.attempts, start=1)
        if item.status == "failed"
    )


def group_of(purchase: PurchaseSeen) -> str:
    """The documented cause of the newest failure. An uncertain one is never guessed."""
    diagnoses = diagnoses_of(purchase)
    if not diagnoses:
        return LEFT_CHECKOUT
    newest = diagnoses[-1]
    if newest.status is CauseStatus.DOCUMENTED:
        return str(newest.documented_cause)
    return newest.status.value


@dataclass(slots=True)
class _Job:
    option: Option | None = None
    decided: bool = False
    # No more messages. A link can still be open.
    silent: bool = False
    closed: bool = False
    send_at: float = 0
    ticket: str | None = None
    messages: int = 0
    links: int = 0
    link_id: str | None = None
    link_ends_at: float = 0
    link_unclear: bool = False
    second_payments: int = 0
    refund_ticket: str | None = None


class NoOutreach:
    """Nobody writes. Customers who come back by themselves still pay."""

    name = "no_outreach"

    async def start(self, tools: ShopTools) -> None:
        pass

    async def webhook(self, webhook: Webhook, now: float) -> None:
        pass

    async def tick(self, now: float) -> None:
        pass

    async def finish(self) -> None:
        pass


@dataclass(slots=True)
class Strategy:
    """The shared part. A strategy implements `choose`."""

    guard: Guard
    jobs: dict[str, _Job] = field(default_factory=dict)
    tools: CommercialTools | None = None
    name: str = "strategy"

    async def choose(
        self, purchase: PurchaseSeen, now: float, *, needs_person: bool
    ) -> Option | None:
        raise NotImplementedError

    async def start(self, tools: ShopTools) -> None:
        self.tools = tools  # type: ignore[assignment]  # The commercial world is the only host.

    async def webhook(self, webhook: Webhook, now: float) -> None:
        pass  # The shop's own records already hold the news. See `purchases()`.

    async def finish(self) -> None:
        pass

    def _shop(self) -> CommercialTools:
        assert self.tools is not None
        return self.tools

    async def tick(self, now: float) -> None:
        for purchase in self._shop().purchases():
            job = self.jobs.setdefault(purchase.reference, _Job())
            self._look_for_second_payment(purchase, job)
            if job.closed:
                continue
            reason = self.guard.stop_reason(purchase, now)
            if reason is not None:
                self._close(purchase, job, reason, now)
            elif not job.silent:
                await self._work(purchase, job, now)

    def _look_for_second_payment(self, purchase: PurchaseSeen, job: _Job) -> None:
        shop = self._shop()
        # When a refund is known, a further second payment is asked about again.
        job.second_payments = min(job.second_payments, max(len(purchase.payments_kept) - 1, 0))
        if len(purchase.payments_kept) - 1 > job.second_payments:
            job.second_payments = len(purchase.payments_kept) - 1
            job.refund_ticket = shop.ask_person(purchase.reference, "double_payment")
        if job.refund_ticket and shop.person_answer(job.refund_ticket) is not Answer.WAITING:
            shop.refund_second_payment(purchase.reference)
            job.refund_ticket = None

    def _close(self, purchase: PurchaseSeen, job: _Job, reason: str, now: float) -> None:
        shop, job.silent = self._shop(), True
        if job.link_unclear:
            # A link that may exist is looked for until it is found or could no longer be paid.
            found = shop.find_link(f"{purchase.reference}-{job.links}")
            if found is None and now < job.link_ends_at:
                return
            job.link_id, job.link_unclear = found.link_id if found else None, False
        self._withdraw(job)
        job.closed = True
        shop.note(purchase.reference, "closed", reason=reason)

    def _withdraw(self, job: _Job) -> None:
        if job.link_id is not None:
            # Refused means paid or expired: nothing is open any more.
            with suppress(RequestRefusedError):
                self._shop().cancel_link(job.link_id)
            job.link_id = None

    async def _work(self, purchase: PurchaseSeen, job: _Job, now: float) -> None:
        shop = self._shop()
        if not job.decided:
            times = [self.guard.ready_at(purchase, route) for route in Route]
            if any(at is None for at in times) or min(at for at in times if at is not None) > now:
                return
            needs_person = self.guard.needs_person(purchase)
            job.option = await self.choose(purchase, now, needs_person=needs_person)
            job.decided = True
            shop.note(
                purchase.reference,
                "decided",
                group=group_of(purchase),
                option=key_of(job.option),
                needs_person=needs_person,
            )
            if job.option is None:
                job.silent = True
                return
            job.send_at = self._when(purchase, job.option, now)
            if needs_person:
                job.ticket = shop.ask_person(purchase.reference, "approval")
        assert job.option is not None
        if job.ticket is not None:
            answer = shop.person_answer(job.ticket)
            if answer is Answer.WAITING:
                return
            job.ticket = None
            if answer is Answer.NO:
                job.silent = True
                return
            job.send_at = max(job.send_at, self._when(purchase, job.option, now))
        if now >= job.send_at:
            self._send(purchase.reference, job, job.option, now)

    def _when(self, purchase: PurchaseSeen, option: Option, now: float) -> float:
        ready = self.guard.ready_at(purchase, option.route)
        at = next_open(max(now, ready if ready is not None else now + ASK_AGAIN))
        hour = at % DAY / 60
        if option.timing is Timing.EVENING and hour < EVENING[0]:
            at = at // DAY * DAY + EVENING[0] * 60
        return at

    def _send(self, reference: str, job: _Job, option: Option, now: float) -> None:
        """Check once more, then write. Without an answer from Razorpay nobody is written to."""
        shop = self._shop()
        try:
            fresh = shop.read_purchase(reference)
        except AnswerLostError:
            shop.note(reference, "held_state_unknown")
            job.send_at = next_open(now + ASK_AGAIN)
            return
        reason = self.guard.stop_reason(fresh, now)
        if reason is not None:
            self._close(fresh, job, reason, now)
            return
        at = self._when(fresh, option, now)
        if at > now:  # A newer failure, or the hours are over.
            job.send_at = at
            return
        if option.route is Route.PAYMENT_LINK and not self._has_link(reference, job, now):
            return
        try:
            shop.write_to_customer(reference, option.route, option.hint, job.link_id)
        except RequestRefusedError:
            job.silent = True
            return
        job.messages += 1
        job.send_at = next_open(now + REMINDER_AFTER)
        job.silent = not option.reminder or job.messages >= MAX_MESSAGES

    def _has_link(self, reference: str, job: _Job, now: float) -> bool:
        """At most one open link. After an unclear answer, look for it before trying again."""
        shop = self._shop()
        if job.link_id is not None:
            if job.link_ends_at - now >= LINK_TIME_LEFT:
                return True
            self._withdraw(job)
        if not job.link_unclear:
            job.links += 1
        name = f"{reference}-{job.links}"
        try:
            view = shop.find_link(name) if job.link_unclear else None
            if view is None:
                job.link_unclear = True  # Written down before the call.
                view = shop.link_for(reference, link_reference=name, expires_at=now + LINK_LIFETIME)
                job.link_ends_at = now + LINK_LIFETIME
        except (AnswerLostError, ReferenceAlreadyUsedError):
            job.link_ends_at = now + LINK_LIFETIME
            job.send_at = now + ASK_AGAIN
            return False
        job.link_id, job.link_unclear = view.link_id, False
        return True


@dataclass(slots=True)
class FixedRules(Strategy):
    """The same action for everybody."""

    route: Route = Route.ORIGINAL_ORDER

    async def choose(
        self, purchase: PurchaseSeen, now: float, *, needs_person: bool
    ) -> Option | None:
        return Option(self.route)


@dataclass(slots=True)
class RandomChoice(Strategy):
    """For learning only: chance decides, so the groups can be compared with each other."""

    seed: str = ""
    left_alone: float = 1 / 3

    async def choose(
        self, purchase: PurchaseSeen, now: float, *, needs_person: bool
    ) -> Option | None:
        luck = Luck(f"commercial/explore/{self.seed}")
        if luck.happens(self.left_alone, purchase.reference, "alone"):
            return None
        return OPTIONS[int(luck.number(purchase.reference, "option") * len(OPTIONS))]


class ValueOf(Protocol):
    def value_minor(
        self, group: str, option: Option, amount_minor: int, *, needs_person: bool
    ) -> float: ...


@dataclass(slots=True)
class ValueSelection(Strategy):
    """The option with the highest expected gain over leaving the customer alone."""

    table: ValueOf | None = None

    def best(
        self, purchase: PurchaseSeen, *, needs_person: bool, group: str | None = None
    ) -> Option | None:
        assert self.table is not None
        table, group = self.table, group or group_of(purchase)
        values = [
            (
                table.value_minor(group, item, purchase.amount_minor, needs_person=needs_person),
                item,
            )
            for item in OPTIONS
        ]
        value, option = max(values, key=lambda pair: pair[0])
        return option if value > 0 else None

    async def choose(
        self, purchase: PurchaseSeen, now: float, *, needs_person: bool
    ) -> Option | None:
        return self.best(purchase, needs_person=needs_person)


# ---- the place of the future AI Recovery Strategist ---------------------------------------------


@dataclass(frozen=True, slots=True)
class Packet:
    """What a proposer may see. No contact, no provider ID, no shop number, no exact amount."""

    group: str
    possible_causes: tuple[str, ...]
    gaps: tuple[str, ...]
    documented_advice: tuple[str, ...]
    methods_tried: tuple[str, ...]
    failed_attempts: int
    minutes_since_last_event: int
    amount_band: str
    local_hour: int
    needs_person: bool
    allowed: tuple[str, ...]


class Proposer(Protocol):
    async def propose(self, packet: Packet) -> object: ...


def _amount_band(amount_minor: int) -> str:
    for limit, name in ((100_000, "below Rs 1,000"), (1_000_000, "Rs 1,000 to 9,999")):
        if amount_minor < limit:
            return name
    return "Rs 10,000 or more"


@dataclass(slots=True)
class StrategistSlot(ValueSelection):
    """Only the place and its rules. No proposer exists yet, so this arm has never been run.

    A proposal counts only when it is one of the allowed keys. Otherwise the table decides.
    """

    proposer: Proposer | None = None

    async def choose(
        self, purchase: PurchaseSeen, now: float, *, needs_person: bool
    ) -> Option | None:
        if self.proposer is None:
            raise RuntimeError("The AI Recovery Strategist is not built. There is nothing to run")
        by_table = self.best(purchase, needs_person=needs_person)
        diagnoses = diagnoses_of(purchase)
        newest = diagnoses[-1] if diagnoses else None
        allowed: dict[str, Option | None] = {NO_CONTACT: None} | {o.key: o for o in OPTIONS}
        last = max((item.changed_at for item in purchase.attempts), default=purchase.opened_at)
        packet = Packet(
            group=group_of(purchase),
            possible_causes=tuple(newest.possible_causes) if newest else (),
            gaps=tuple(newest.gaps) if newest else (),
            documented_advice=tuple(newest.advice) if newest else (),
            methods_tried=tuple(dict.fromkeys(item.method for item in purchase.attempts)),
            failed_attempts=len(diagnoses),
            minutes_since_last_event=round(now - last),
            amount_band=_amount_band(purchase.amount_minor),
            local_hour=int(now % DAY // 60),
            needs_person=needs_person,
            allowed=tuple(allowed),
        )
        chosen, result = by_table, "agreed"
        try:
            answer: Any = await self.proposer.propose(packet)
        except Exception as error:  # noqa: BLE001 - a broken proposer must not stop recovery
            result = f"failed: {type(error).__name__}"
        else:
            if not isinstance(answer, str) or answer not in allowed:
                result = "discarded: not an allowed option"
            else:
                chosen = allowed[answer]
                result = "agreed" if chosen == by_table else "overruled the table"
        self._shop().note(
            purchase.reference,
            "strategist",
            result=result,
            table=key_of(by_table),
            chosen=key_of(chosen),
        )
        return chosen
