"""What one candidate may still ask: requests, tokens, money, and the plan of the account.

Every request is written down with the most it can cost **before** it leaves. Only the numbers of
the provider make it less. So after a crash, a second start or an answer that never came, the
counts are too high and never too low.
"""

import asyncio
import hashlib
import json
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import httpx2

from app.evaluation.messages.compare_plan import (
    BENCHMARKS,
    Candidate,
    ComparisonPlan,
    careful_input_tokens,
    cost_of,
)
from app.evaluation.messages.runner import OtherRunError
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProviderError,
    EvidenceInvestigatorProviderReason,
)
from app.integrations.structured_output import StructuredAnswer, StructuredTransport
from app.services.customer_message_readers import CUT_OFF, NotAskedError

MINUTE: Final = 60.0
DAY: Final = 86_400.0
# A longer wait is a used-up day and not a short pause.
LONGEST_WAIT: Final = 90.0
# The provider may count a little differently than we do.
PART_OF_A_MINUTE: Final = 0.9
# So a request that a provider never accepts, or cuts off each time, does not use up the plan.
WITHOUT_AN_ANSWER_IN_A_ROW: Final = 2
KEPT_HEADERS: Final = re.compile(r"^(x-ratelimit-.*|retry-after)$")
# Which number of the plan the provider repeats in each answer.
NAMED_IN_ANSWERS: Final = {
    "x-ratelimit-limit-requests": "requests_per_day",
    "x-ratelimit-limit-tokens": "tokens_per_minute",
}
_REFUSED: Final = frozenset(
    {EvidenceInvestigatorFailureKind.ACCESS_DENIED, EvidenceInvestigatorFailureKind.CONFIGURATION}
)
Send = Callable[[httpx2.Request], Awaitable[httpx2.Response]]


# --- One run for one plan. ----------------------------------------------------------------------

# Beside the plans: which folder an approved plan runs in.
RUNS: Final = BENCHMARKS / "message-comparison"


class RunInUseError(OtherRunError):
    """Another process works in this folder, or the plan already runs in another one."""


@contextmanager
def only_one(folder: Path) -> Iterator[None]:
    """Two processes must not count beside each other. The lock ends with its process, also after a
    crash. SQLite is used because its lock works alike on Windows and Linux."""
    folder.mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(folder / "run.lock", timeout=0, isolation_level=None)
    try:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            raise RunInUseError("Another process is running in this folder") from None
        yield
    finally:
        lock.close()


def one_folder_only(plan: ComparisonPlan, folder: Path, logs: list[Path]) -> None:
    """An approval is for one run. In a second folder everything would be counted from zero."""
    here = {
        "plan_sha256": plan.fingerprint(),
        "folder": folder.name,
        "folder_sha256": hashlib.sha256(str(folder.resolve()).encode()).hexdigest(),
    }
    note = RUNS / f"run-of-{plan.fingerprint()[:16]}.json"
    if note.exists():
        if json.loads(note.read_text("utf-8")) != here:
            raise RunInUseError(f"This plan already has its run in another folder: {note.name}")
        if not all(log.exists() for log in logs):
            raise RunInUseError("The counts of this run are gone, so nobody knows what is left")
        return
    for log in logs:
        log.touch()
    try:
        with note.open("x", encoding="utf-8") as file:
            file.write(json.dumps(here, indent=2) + "\n")
    except FileExistsError:
        raise RunInUseError("This plan was started in another folder just now") from None


# --- What was asked, and what it used. ----------------------------------------------------------


@dataclass(slots=True)
class Asked:
    """One request. Without the numbers of the provider everything reserved stays counted."""

    at: float
    message: str | None
    reserved_input: int
    reserved_output: int
    ended: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    limits: Mapping[str, str] | None = None

    @property
    def measured(self) -> bool:
        return self.input_tokens is not None and self.output_tokens is not None

    @property
    def counted(self) -> tuple[int, int]:
        if self.input_tokens is None or self.output_tokens is None:
            return self.reserved_input, self.reserved_output
        return self.input_tokens, self.output_tokens

    @property
    def tokens(self) -> int:
        return sum(self.counted)


def cut_torn_end(file: Path) -> None:
    """A process that died while it wrote can leave half a line. No request had left for it, and an
    answer without its line stays counted as reserved."""
    content = file.read_bytes() if file.exists() else b""
    if content and not content.endswith(b"\n"):
        whole = content[: content.rfind(b"\n") + 1]
        with file.open("r+b") as opened:
            opened.truncate(len(whole))


class Ledger:
    """One file for each candidate. It is written before a request leaves and after it ended."""

    def __init__(self, file: Path) -> None:
        self._file, self.asked = file, list[Asked]()
        for line in file.read_text("utf-8").splitlines() if file.exists() else ():
            entry = json.loads(line)
            if entry["event"] == "request":
                self.asked.append(
                    Asked(
                        entry["at"],
                        entry["message"],
                        entry["reserved_input"],
                        entry["reserved_output"],
                    )
                )
            else:
                self._end(entry)

    def _end(self, entry: Mapping[str, Any]) -> None:
        one = self.asked[-1]
        one.ended = entry.get("kind", "answer")
        one.limits = entry["limits"]
        for name in ("input_tokens", "output_tokens", "thinking_tokens"):
            setattr(one, name, entry.get(name))

    def _write(self, entry: Mapping[str, object]) -> None:
        with self._file.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
            file.flush()
            os.fsync(file.fileno())

    def request(self, one: Asked, prompt: str) -> None:
        self._write(
            {
                "event": "request",
                "number": len(self.asked) + 1,
                "at": one.at,
                "message": one.message,
                "prompt": prompt,
                "reserved_input": one.reserved_input,
                "reserved_output": one.reserved_output,
            }
        )
        self.asked.append(one)

    def end(self, **entry: object) -> None:
        self._write(entry | {"number": len(self.asked)})
        self._end(entry)

    @property
    def tokens(self) -> int:
        return sum(one.tokens for one in self.asked)

    def cost(self, candidate: Candidate, *, measured_only: bool = False) -> Decimal | None:
        chosen = [one for one in self.asked if one.measured or not measured_only]
        given, written = (sum(one.counted[part] for one in chosen) for part in (0, 1))
        return cost_of(candidate.price, given, written)


def summary(candidate: Candidate, ledger: Ledger) -> dict[str, Any]:
    """Measured, and apart from it what is counted because nobody told us."""
    answered = [one for one in ledger.asked if one.measured]
    thinking = [one.thinking_tokens for one in answered if one.thinking_tokens is not None]
    counted, measured = ledger.cost(candidate), ledger.cost(candidate, measured_only=True)
    times: dict[str, int] = {}
    for one in ledger.asked:
        if one.message is not None:
            times[one.message] = times.get(one.message, 0) + 1
    return {
        "measured": {
            "requests_with_token_counts": len(answered),
            "input_tokens": sum(one.input_tokens or 0 for one in answered),
            "output_tokens": sum(one.output_tokens or 0 for one in answered),
            # Part of the output. None: the provider never said it.
            "of_them_thinking": sum(thinking) if thinking else None,
            "cost": None if measured is None else float(measured),
        },
        # This is what the limits of the plan are compared with. It can only be too high.
        "counted_against_the_plan": {
            "requests": len(ledger.asked),
            "tokens": ledger.tokens,
            "cost": None if counted is None else float(counted),
            "requests_without_token_counts": len(ledger.asked) - len(answered),
        },
        "allowed_by_the_plan": {
            "requests": candidate.max_requests,
            "tokens": candidate.max_tokens,
            "cost": candidate.spending_limit,
        },
        "currency": candidate.price.currency if candidate.price is not None else None,
        "asked_more_than_once": sorted(name for name, count in times.items() if count > 1),
    }


# --- The line to a provider. --------------------------------------------------------------------


async def over_the_network(request: httpx2.Request) -> httpx2.Response:
    # A client of its own, so that the proxy and certificates of the environment are used.
    async with httpx2.AsyncClient(follow_redirects=False) as client:
        answer = await client.send(request)
    kept = {
        name: value
        for name, value in answer.headers.items()
        if name.lower() not in {"content-encoding", "content-length", "transfer-encoding"}
    }
    return httpx2.Response(
        answer.status_code, headers=kept, content=answer.content, request=request
    )


class Line(httpx2.AsyncBaseTransport):
    """It remembers what the provider says about its limits, and ends every request on time."""

    def __init__(self, send: Send, *, seconds: float) -> None:
        self._send, self._seconds = send, seconds
        # None: no answer came at all.
        self.limits: dict[str, str] | None = None

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.limits = None
        try:
            # For the whole answer and for both. By itself the client of Groq limits each step only.
            async with asyncio.timeout(self._seconds):
                answer = await self._send(request)
        except TimeoutError:
            raise httpx2.ReadTimeout("No answer in time", request=request) from None
        self.limits = {
            name.lower(): value
            for name, value in answer.headers.items()
            if KEPT_HEADERS.match(name.lower())
        }
        return answer


# --- The connection. ----------------------------------------------------------------------------


class CountedConnection:
    """One candidate: counted, limited and written down in the same way for every provider."""

    def __init__(
        self,
        inner: StructuredTransport,
        line: Line,
        file: Path,
        *,
        candidate: Candidate,
        max_output_tokens: int,
        names: Mapping[str, str],
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.provider_name, self.model_name = inner.provider_name, inner.model_name
        self.variant = getattr(inner, "variant", None)
        self._inner, self._line, self._candidate = inner, line, candidate
        self._most_output, self._names = max_output_tokens, names
        self._sleep, self._now = sleep, now
        self.ledger = Ledger(file)
        # The rest is about this start only. A person may start again.
        self._asked_here = self._in_a_row = 0
        self._left_today: str = ""
        self._stop: str | None = None
        self.waited = 0.0

    def _wrong_account(self) -> str | None:
        """Free is only what the owner read and what every answer repeats."""
        limits, asked = self._candidate.limits, self.ledger.asked
        if self._candidate.access == "paid":
            return None
        if limits is None:
            return "Nobody named the limits of the free plan"
        seen = [item.limits for item in asked if item.limits is not None]
        for header, name in NAMED_IN_ANSWERS.items():
            named = str(getattr(limits, name))
            for said in seen:
                if said.get(header, named) != named:
                    return f"The plan says free with {name} {named}, the provider {said[header]}"
            if any(item.ended == "answer" and header not in (item.limits or {}) for item in asked):
                return f"An answer does not name its limit ({header}), so free is not shown"
        if self._asked_here and not any(NAMED_IN_ANSWERS.keys() <= said.keys() for said in seen):
            return "The provider has not named its limits yet, so free is not shown"
        return None

    def why_not(self, prompt: str = "") -> str | None:
        """Why the next request may not leave. Without a prompt: why no request may leave."""
        one, asked = self._candidate, self.ledger.asked
        given, written = careful_input_tokens(prompt), self._most_output
        if any(
            item.measured
            and (item.counted[0] > item.reserved_input or item.counted[1] > item.reserved_output)
            for item in asked
        ):
            return "A request used more than was reserved for it, so no limit is safe"
        if (reason := self._wrong_account()) is not None:
            return reason
        if self._stop is not None:
            return self._stop
        if self._in_a_row >= WITHOUT_AN_ANSWER_IN_A_ROW:
            return "The last requests brought no answer"
        if len(asked) >= one.max_requests:
            return "The approved number of requests is used up"
        if self.ledger.tokens + given + written > one.max_tokens:
            return "The next message could go over the approved tokens"
        if one.access == "paid" or one.spending_limit is not None:
            spent, most = self.ledger.cost(one), cost_of(one.price, given, written)
            if spent is None or most is None or one.spending_limit is None:
                return "A paid plan needs a price and a spending limit"
            if spent + most > Decimal(str(one.spending_limit)):
                return "The next message could go over the approved money"
        if self._left_today.isdigit() and int(self._left_today) < 2:
            return "The requests of this day are used up"
        if one.limits is not None:
            today = [item for item in asked if item.at > self._now() - DAY]
            if len(today) >= one.limits.requests_per_day:
                return "The requests of this day are used up"
            most_today = one.limits.tokens_per_day
            used = sum(item.tokens for item in today)
            if most_today is not None and used + given + written > most_today:
                return "The tokens of this day are used up"
        return None

    def _wait(self, seconds: float) -> None:
        if seconds > 0:
            # Our own waiting is no latency of the model.
            self.waited += seconds
            self._sleep(seconds)

    def _wait_for_the_minute(self, needed: int) -> None:
        limits = self._candidate.limits
        if limits is None:
            return
        now = self._now()
        recent = [one for one in self.ledger.asked if one.at > now - MINUTE]
        room = max(needed, int(limits.tokens_per_minute * PART_OF_A_MINUTE)) - needed
        until = now
        while recent and (
            len(recent) >= limits.requests_per_minute or sum(one.tokens for one in recent) > room
        ):
            until = recent.pop(0).at + MINUTE
        self._wait(until - now)

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        try:
            return await self._once(instruction=instruction, prompt=prompt, schema=schema)
        except EvidenceInvestigatorProviderError as error:
            if error.kind is not EvidenceInvestigatorFailureKind.QUOTA_EXHAUSTED:
                raise
            told = error.rate_limit_metadata
            wait = told.retry_after_seconds if told is not None else None
            if wait is None or wait > LONGEST_WAIT:
                self._stop = "The provider's allowance is used up"
                raise
        # Once more, if the provider names a short wait. It is a request like every other one.
        self._wait(wait + 1)
        try:
            return await self._once(instruction=instruction, prompt=prompt, schema=schema)
        except EvidenceInvestigatorProviderError as error:
            if error.kind is EvidenceInvestigatorFailureKind.QUOTA_EXHAUSTED:
                self._stop = "The provider refused twice because of its limits"
            raise

    async def _once(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        if (reason := self.why_not(prompt)) is not None:
            raise NotAskedError(reason)
        given = careful_input_tokens(prompt)
        self._wait_for_the_minute(given + self._most_output)
        # Ctrl+C during a wait ends here, before a request is counted.
        await asyncio.sleep(0)
        self._asked_here += 1
        self.ledger.request(
            Asked(
                self._now(),
                self._names.get(json.loads(prompt)["customer_message"]),
                given,
                self._most_output,
            ),
            prompt,
        )
        try:
            answer = await self._inner.ask(instruction=instruction, prompt=prompt, schema=schema)
        except BaseException as error:
            kind = type(error).__name__
            if isinstance(error, EvidenceInvestigatorProviderError):
                cut = error.reason_code is EvidenceInvestigatorProviderReason.ANSWER_CUT_OFF
                kind = CUT_OFF if cut else error.kind.value
                if error.kind in _REFUSED:
                    self._stop = f"The provider refuses: {error.kind.value}"
            self._in_a_row += 1
            self._note_what_is_left()
            self.ledger.end(event="no_answer", kind=kind, limits=self._line.limits)
            raise
        self._in_a_row = 0
        self._note_what_is_left()
        self.ledger.end(
            event="answer",
            text=answer.text,
            served_model=answer.served_model,
            input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
            thinking_tokens=answer.thinking_tokens,
            limits=self._line.limits,
        )
        return answer

    def _note_what_is_left(self) -> None:
        self._left_today = (self._line.limits or {}).get("x-ratelimit-remaining-requests", "")
