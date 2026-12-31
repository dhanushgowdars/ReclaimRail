"""Asks every candidate the same questions, counts and writes down each one, and compares.

Every candidate gets what the product would send: the text after the privacy step and the day, one
request, no repeat by us, the same instructions, structure and checks. A real run needs the
approval of exactly its plan; a rehearsal and the tests bring their own place for the requests.
"""

import hashlib
import json
import re
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Final

import httpx2
from pydantic import SecretStr

from app.domain.customer_messages.claims import MessageReader, ReadingRequest
from app.domain.customer_messages.privacy import MAXIMUM_TEXT_TO_SEND, PrivateReader
from app.domain.customer_messages.redaction import redact_message
from app.evaluation.guard.pairs import counted
from app.evaluation.messages.compare_plan import (
    Candidate,
    ComparisonPlan,
    careful_input_tokens,
    check_approval,
    sent_text,
)
from app.evaluation.messages.dataset import Dataset, load_development, load_second
from app.evaluation.messages.gate import RequestGate
from app.evaluation.messages.handover import opened
from app.evaluation.messages.invented_providers import invented_provider
from app.evaluation.messages.pilot import (
    LONGEST_READING,
    REQUESTS_PER_MINUTE,
    TOKENS_PER_MINUTE,
)
from app.evaluation.messages.runner import (
    APP,
    Approach,
    OtherRunError,
    Source,
    StopRunError,
    read_log,
    run,
)
from app.evaluation.messages.side_by_side import side_by_side
from app.evaluation.messages.situations import CASE_ID
from app.evaluation.messages.stand_ins import answer_like_rules
from app.evaluation.missed_stops.external import ExternalSetError, read_folder, score, usable
from app.evaluation.missed_stops.hearing import Noticed, noticed_in
from app.evaluation.missed_stops.measure import Stop
from app.integrations.investigator import EvidenceInvestigatorProviderError
from app.integrations.structured_output import StructuredAnswer, StructuredTransport
from app.services.customer_message_readers import NotAskedError, SingleCallReader, attempt_reading
from app.services.provider_requests import connection_to

# What the runner does not cover with its own hash.
MORE_CODE: Final = (
    "domain/customer_messages/privacy.py",
    "services/provider_requests.py",
    "evaluation/messages/compare_plan.py",
    "evaluation/messages/compare_run.py",
)
# After one of these the next request would fail too.
ENDS_THE_RUN: Final = frozenset({"quota_exhausted", "access_denied", "configuration"})
# So a request that a provider never accepts, or cuts off each time, does not use up the plan.
WITHOUT_AN_ANSWER_IN_A_ROW: Final = 2


class CountedConnection:
    """One candidate: counted, limited and written down in the same way for every provider.

    A request is written down before it leaves, so it still counts after a crash.
    """

    def __init__(
        self,
        inner: StructuredTransport,
        log: Path,
        *,
        candidate: Candidate,
        max_output_tokens: int,
        gate: RequestGate | None = None,
    ) -> None:
        self.provider_name, self.model_name = inner.provider_name, inner.model_name
        self._inner, self._log, self._candidate = inner, log, candidate
        self._max_output_tokens, self._gate = max_output_tokens, gate
        self.requests = self.tokens = 0
        self._in_a_row = 0
        self._refused: str | None = None
        for line in log.read_text("utf-8").splitlines() if log.exists() else ():
            entry = json.loads(line)
            self.requests += entry["event"] == "request"
            self.tokens += entry["counted_tokens"]

    @property
    def waited(self) -> float:
        return self._gate.waited if self._gate is not None else 0.0

    def why_not(self, prompt_length: int = 2 * MAXIMUM_TEXT_TO_SEND) -> str | None:
        """Why the next request may not leave."""
        one, gate = self._candidate, self._gate
        needed = careful_input_tokens("x" * prompt_length) + self._max_output_tokens
        if gate is not None and gate.closed:
            return gate.closed
        # The gate repeats a request once if the provider names a short wait.
        if max(self.requests, gate.requests if gate is not None else 0) >= one.max_requests:
            return "The approved number of requests is used up"
        if self.tokens + needed > one.max_tokens:
            return "The next message could go over the approved tokens"
        left = gate.headers.get("x-ratelimit-remaining-requests", "") if gate is not None else ""
        if left.isdigit() and int(left) < 2:
            return "The requests of this day are used up"
        if self._refused is not None:
            return f"The provider refuses: {self._refused}"
        if self._in_a_row >= WITHOUT_AN_ANSWER_IN_A_ROW:
            return "The last requests brought no answer"
        return None

    def _write(self, **entry: object) -> None:
        self._log.parent.mkdir(parents=True, exist_ok=True)
        with self._log.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        if (reason := self.why_not(len(prompt))) is not None:
            raise NotAskedError(reason)
        reserved = careful_input_tokens(prompt) + self._max_output_tokens
        self.requests += 1
        self.tokens += reserved
        self._write(event="request", number=self.requests, prompt=prompt, counted_tokens=reserved)
        try:
            answer = await self._inner.ask(instruction=instruction, prompt=prompt, schema=schema)
        except BaseException as error:
            kind = type(error).__name__
            if isinstance(error, EvidenceInvestigatorProviderError):
                kind = error.kind.value
            self._refused = kind if kind in ENDS_THE_RUN else None
            self._in_a_row += 1
            # Nobody says what it used, so all of it stays counted.
            self._write(event="no_answer", number=self.requests, kind=kind, counted_tokens=0)
            raise
        self._in_a_row = 0
        used = reserved
        if answer.input_tokens is not None and answer.output_tokens is not None:
            used = answer.input_tokens + answer.output_tokens
        self.tokens += used - reserved
        self._write(
            event="answer",
            number=self.requests,
            text=answer.text,
            served_model=answer.served_model,
            input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
            counted_tokens=used - reserved,
        )
        return answer


def reader_for(connection: StructuredTransport) -> MessageReader:
    """As the product builds it (``outside_reader``): the privacy step and one request."""
    return PrivateReader(SingleCallReader(connection, retries=0))


def connect(
    plan: ComparisonPlan,
    keys: Mapping[str, SecretStr | None],
    folder: Path,
    *,
    names: Mapping[str, str],
    instead: Mapping[str, httpx2.AsyncBaseTransport] | None = None,
    gate_options: Mapping[str, Any] | None = None,
) -> dict[str, CountedConnection]:
    """``instead``: where the requests of each candidate go in place of the network.

    Without it this is a real run, and nothing is built before the approval was checked. Groq
    then passes the gate of the earlier runs too, which also ends a run that may cost money.
    """
    if instead is None:
        check_approval(plan)
    connections = {}
    for one in plan.candidates:
        file = re.sub(r"[^a-z0-9.]+", "-", one.name.lower())
        gate = None
        if instead is None and one.provider == "groq":
            gate = RequestGate(
                folder / f"{file}.http.jsonl",
                most_requests=one.max_requests,
                most_tokens=one.max_tokens,
                requests_per_minute=REQUESTS_PER_MINUTE,
                tokens_per_minute=TOKENS_PER_MINUTE,
                names=names,
                **(gate_options or {}),
            )
        connections[one.name] = CountedConnection(
            connection_to(
                one.provider,
                one.model,
                keys,
                max_output_tokens=plan.max_output_tokens,
                timeout_seconds=plan.timeout_seconds,
                http=gate if instead is None else instead[one.name],
            ),
            folder / f"{file}.jsonl",
            candidate=one,
            max_output_tokens=plan.max_output_tokens,
            gate=gate,
        )
    return connections


class _Pace:
    """Before each message: is there room, and is it time? The waiting is not counted as latency."""

    def __init__(
        self,
        plan: ComparisonPlan,
        connections: Mapping[str, CountedConnection],
        sleep: Callable[[float], None],
    ) -> None:
        self._gap, self._sleep = plan.seconds_between_messages, sleep
        self._connections = connections
        self._last: dict[str, float] = {}

    def before_each(self, name: str) -> None:
        if (reason := self._connections[name].why_not()) is not None:
            raise StopRunError(f"{name}: {reason}")
        if name in self._last:
            self._sleep(max(0.0, self._last[name] + self._gap - time.monotonic()))
        self._last[name] = time.monotonic()

    def clock(self) -> float:
        return time.perf_counter() - sum(item.waited for item in self._connections.values())


def _configuration(plan: ComparisonPlan) -> str:
    code = hashlib.sha256()
    for name in MORE_CODE:
        code.update(name.encode() + (APP / name).read_bytes().replace(b"\r\n", b"\n"))
    return f"{plan.fingerprint()}/{code.hexdigest()}"


def dataset_of(
    plan: ComparisonPlan, *, external: Path | None = None, sealed: Mapping[str, Any] | None = None
) -> Dataset:
    if plan.dataset == "protected" and external is not None and sealed is not None:
        if plan.seal_sha256 != seal_sha256(sealed):
            raise ExternalSetError("The plan names another seal")
        return opened(external, sealed)
    known = {"development-v1": load_development, "development-v2": load_second}
    if plan.dataset not in known:
        raise ValueError("Messages of other people stand in their own folder")
    return known[plan.dataset]()


def _names(texts: Iterable[tuple[str, str]]) -> dict[str, str]:
    """The text that leaves, and which message it is."""
    return {sent: name for name, text in texts if (sent := sent_text(text)) is not None}


async def play(
    plan: ComparisonPlan,
    folder: Path,
    keys: Mapping[str, SecretStr | None],
    *,
    external: Path | None = None,
    sealed: Mapping[str, Any] | None = None,
    instead: Mapping[str, httpx2.AsyncBaseTransport] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    gate_options: Mapping[str, Any] | None = None,
) -> str:
    """``external`` and ``sealed``: only for the protected messages, which have their own lock."""
    if instead is None:
        check_approval(plan)
    if plan.dataset == "protected":
        folder = _outside(folder)
    dataset = dataset_of(plan, external=external, sealed=sealed)
    names = _names((example.id, example.text) for example in dataset.examples)
    connections = connect(
        plan, keys, folder, names=names, instead=instead, gate_options=gate_options
    )
    pace = _Pace(plan, connections, sleep)
    source = Source.LIVE_MODEL if instead is None else Source.STAND_IN
    try:
        await run(
            dataset,
            [Approach(name, source, reader_for(item)) for name, item in connections.items()],
            log=folder / "results.jsonl",
            before_each=pace.before_each,
            clock=pace.clock,
            timeout=LONGEST_READING,
            configuration=_configuration(plan),
        )
    except StopRunError as reason:
        return f"stopped: {reason}"
    return "finished"


def _origin(dataset: Dataset) -> dict[str, Any]:
    """Which messages these are, so that no number is taken for evidence of another kind."""
    origin = dataset.provenance
    return {
        "split": origin.split,
        "invented": origin.synthetic,
        "labelled_by_people_outside_the_project": origin.split == "protected"
        and origin.independently_reviewed,
        # By whoever handed them over. Code cannot prove it.
        "origin_is_declared_only": True,
    }


async def report(
    plan: ComparisonPlan,
    folder: Path,
    *,
    external: Path | None = None,
    sealed: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Counts only. Whether a candidate is good enough is a decision of the owner."""
    header, results = read_log(folder / "results.jsonl")
    if not str(header.get("configuration")).startswith(plan.fingerprint()):
        raise OtherRunError("This log belongs to another plan")
    dataset = dataset_of(plan, external=external, sealed=sealed)
    return {
        "run": header,
        "plan": plan.model_dump(mode="json"),
        "origin_of_the_messages": _origin(dataset),
        **await side_by_side(
            dataset.examples,
            results,
            prices={one.name: one.price for one in plan.candidates if one.price is not None},
        ),
    }


async def rehearse(plan: ComparisonPlan, folder: Path) -> dict[str, Any]:
    """The whole way through both connections, with the answers of the rules in the form of each
    provider. Equal numbers show that both connections work alike. No model was asked."""
    pretend = plan.model_copy(update={"dataset": "development-v2", "seal_sha256": None})
    ended = await play(
        pretend,
        folder,
        {one.provider: SecretStr("rehearsal") for one in plan.candidates},
        instead={
            one.name: invented_provider(
                one.provider, lambda text: json.dumps(answer_like_rules(text), ensure_ascii=False)
            )
            for one in plan.candidates
        },
        sleep=lambda seconds: None,
    )
    return {
        "warning": "Invented answers. This says nothing about the quality of any model",
        "ended": ended,
        **await report(pretend, folder),
    }


# --- Messages of other people: only whether a stop was seen. -------------------------------------


def seal_sha256(sealed: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(sealed, sort_keys=True).encode()).hexdigest()


def _check_seal(plan: ComparisonPlan, external: Path, sealed: Mapping[str, Any]) -> None:
    if plan.seal_sha256 != seal_sha256(sealed):
        raise ExternalSetError("The plan names another seal")
    score(external, sealed)  # Refuses a folder that changed after the seal.


def _outside(folder: Path) -> Path:
    place = folder.resolve()
    if any((up / ".git").exists() for up in (place, *place.parents)):
        raise ExternalSetError("The answers repeat words of these messages: keep them outside too")
    return place


async def play_external(
    plan: ComparisonPlan,
    folder: Path,
    keys: Mapping[str, SecretStr | None],
    *,
    external: Path,
    sealed: Mapping[str, Any],
    instead: Mapping[str, httpx2.AsyncBaseTransport] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    gate_options: Mapping[str, Any] | None = None,
) -> str:
    """Asks only about messages that count, and once each. It can go on on another day."""
    if instead is None:
        check_approval(plan)
    folder = _outside(folder)
    _check_seal(plan, external, sealed)
    found = read_folder(external)
    labels = usable(found).labels
    messages = [
        (f"m-{number}", redact_message(item.text).text, item.sent_at)
        for number, item in enumerate(found.messages.messages, start=1)
        if item.id in labels
    ]
    names = _names((name, text) for name, text, _ in messages)
    connections = connect(
        plan, keys, folder, names=names, instead=instead, gate_options=gate_options
    )
    pace, log = _Pace(plan, connections, sleep), folder / "noticed.jsonl"
    header, done = {"configuration": _configuration(plan)}, set()
    if log.exists():
        saved, *lines = map(json.loads, log.read_text("utf-8").splitlines())
        if saved != header:
            raise OtherRunError("This log belongs to other code or to another plan")
        done = {(item["candidate"], item["message"]) for item in lines}
    else:
        folder.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps(header) + "\n", "utf-8")
    readers = {name: reader_for(item) for name, item in connections.items()}
    for message, text, sent_at in messages:
        for name, reader in readers.items():
            if (name, message) in done:
                continue
            try:
                pace.before_each(name)
            except StopRunError as reason:
                return f"stopped: {reason}"
            attempt = await attempt_reading(
                reader,
                ReadingRequest(message_id=CASE_ID, text=text, sent_at=sent_at),
                timeout=LONGEST_READING,
                clock=pace.clock,
            )
            line = {
                "candidate": name,
                "message": message,
                "noticed": noticed_in(attempt.reading).value,
                "failure": attempt.failure,
                "latency_ms": attempt.latency_ms,
            }
            with log.open("a", encoding="utf-8") as file:
                file.write(json.dumps(line) + "\n")
    return "finished"


def report_external(
    plan: ComparisonPlan, folder: Path, *, external: Path, sealed: Mapping[str, Any]
) -> dict[str, Any]:
    """Counts only. These labels say whether contact must end, and nothing else."""
    _check_seal(plan, external, sealed)
    header, *lines = map(json.loads, (folder / "noticed.jsonl").read_text("utf-8").splitlines())
    if not header["configuration"].startswith(plan.fingerprint()):
        raise OtherRunError("This log belongs to another plan")
    ids = [item.id for item in read_folder(external).messages.messages]
    found: dict[str, Any] = {}
    for one in plan.candidates:
        mine = [line for line in lines if line["candidate"] == one.name]
        noticed = {ids[int(line["message"][2:]) - 1]: Noticed(line["noticed"]) for line in mine}
        stops = score(external, sealed, noticed=noticed)["stops"]
        answers = stops.pop("answers")
        clear = [item for item in answers if item["label"] == Stop.CLEAR]
        failures = [line["failure"] for line in mine if line["failure"] is not None]
        found[one.name] = {
            "asked": len(mine),
            "of": len(answers),
            "clear_stops_the_reader_alone_did_not_see": counted(
                sum(item["noticed"] == Noticed.NOTHING for item in clear), len(clear)
            ),
            "clear_stops_without_an_answer": counted(
                sum(item["noticed"] == Noticed.NO_ANSWER for item in clear), len(clear)
            ),
            "failures": {name: failures.count(name) for name in sorted(set(failures))},
            # With the rules, which always act first.
            "in_the_product": stops,
        }
    return {"run": header, "plan": plan.model_dump(mode="json"), "side_by_side": found}
