"""Asks every candidate the same questions, counts and writes down each one, and compares.

Every candidate gets what the product would send: the text after the privacy step and the day, one
request, no repeat by us, the same instructions, structure and checks. A real run needs the
approval of exactly its plan; a rehearsal and the tests bring their own place for the requests.
"""

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

import httpx2
from pydantic import SecretStr

from app.core.config import Settings
from app.domain.customer_messages.claims import MessageReader, MessageReading, ReadingRequest
from app.domain.customer_messages.model_output import prompt_fingerprint
from app.domain.customer_messages.privacy import PrivateReader
from app.domain.customer_messages.redaction import redact_message
from app.evaluation.guard.pairs import counted
from app.evaluation.messages import compare_limits
from app.evaluation.messages.compare_limits import (
    CountedConnection,
    Ledger,
    Line,
    begin,
    cut_torn_end,
    has_asked,
    note_the_folder,
    only_one,
    runs_here,
    summary,
)
from app.evaluation.messages.compare_plan import (
    Candidate,
    ComparisonPlan,
    check_approval,
    sent_text,
)
from app.evaluation.messages.dataset import Dataset, load_development, load_second
from app.evaluation.messages.handover import opened
from app.evaluation.messages.invented_providers import invented_limits, invented_provider
from app.evaluation.messages.pilot import LONGEST_READING
from app.evaluation.messages.runner import (
    APP,
    MEASURED_CODE,
    Approach,
    OtherRunError,
    Source,
    StopRunError,
    read_log,
    run,
    saved_lines,
)
from app.evaluation.messages.side_by_side import NothingToCompareError, side_by_side
from app.evaluation.messages.situations import CASE_ID
from app.evaluation.messages.stand_ins import answer_like_rules
from app.evaluation.missed_stops.external import ExternalSetError, read_folder, score, usable
from app.evaluation.missed_stops.hearing import Noticed, noticed_in
from app.evaluation.missed_stops.measure import Stop
from app.integrations.structured_output import StructuredTransport
from app.services.customer_message_readers import SingleCallReader, attempt_reading
from app.services.provider_requests import MEASURED_EFFORT, connection_to

# What the runner does not cover with its own hash.
MORE_CODE: Final = (
    "domain/customer_messages/privacy.py",
    "services/provider_requests.py",
    "evaluation/messages/compare_limits.py",
    "evaluation/messages/compare_plan.py",
    "evaluation/messages/compare_run.py",
    "evaluation/missed_stops/hearing.py",
)
# With this room for an answer the product asks, unless an operator sets another one.
PRODUCT_ROOM: Final = Settings.model_fields["customer_message_ai_max_output_tokens"].default
# The provider took no message, so nothing is known about the candidate. It is asked again later.
NOT_TAKEN: Final = frozenset(
    {"provider_quota_exhausted", "provider_access_denied", "provider_configuration"}
)


def reader_for(connection: StructuredTransport) -> MessageReader:
    """As the product builds it (``outside_reader``): the privacy step and one request."""
    return PrivateReader(SingleCallReader(connection, retries=0))


def _variant(plan: ComparisonPlan, one: Candidate) -> str | None:
    """How a candidate is asked otherwise than by the product: thinking, and room for the answer.
    It stands in the reader's version, so the result counts for no reader of the product."""
    usual = MEASURED_EFFORT.get(one.model) if one.provider == "groq" else None
    other: list[str] = [one.thinking] if one.thinking != usual else []
    other += [str(plan.max_output_tokens)] if plan.max_output_tokens != PRODUCT_ROOM else []
    return ":".join(other) or None


def _ledger_of(folder: Path, one: Candidate) -> Path:
    return folder / f"{re.sub(r'[^a-z0-9.]+', '-', one.name.lower())}.jsonl"


def connect(
    plan: ComparisonPlan,
    keys: Mapping[str, SecretStr | None],
    folder: Path,
    *,
    names: Mapping[str, str],
    instead: Mapping[str, httpx2.AsyncBaseTransport] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, CountedConnection]:
    """``instead``: where the requests of each candidate go in place of the network.

    Without it this is a real run, and nothing is built before the approval was checked.
    """
    if instead is None:
        check_approval(plan)
    connections = {}
    for one in plan.candidates:
        line = Line(
            compare_limits.over_the_network
            if instead is None
            else instead[one.name].handle_async_request,
            seconds=plan.timeout_seconds,
        )
        connections[one.name] = CountedConnection(
            connection_to(
                one.provider,
                one.model,
                keys,
                max_output_tokens=plan.max_output_tokens,
                timeout_seconds=plan.timeout_seconds,
                thinking=one.thinking,
                http=line,
            ),
            line,
            _ledger_of(folder, one),
            candidate=one,
            max_output_tokens=plan.max_output_tokens,
            names=names,
            variant=_variant(plan, one),
            sleep=sleep,
        )
    return connections


def _end_by_hand() -> None:
    """Ctrl+C can be lost while an answer arrives: Python 3.11 then returns the answer instead."""
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError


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
        _end_by_hand()
        if (reason := self._connections[name].why_not()) is not None:
            raise StopRunError(f"{name}: {reason}")
        if name in self._last:
            self._sleep(max(0.0, self._last[name] + self._gap - time.monotonic()))
            _end_by_hand()
        self._last[name] = time.monotonic()

    def left_open(self, name: str, failure: str | None) -> str | None:
        """Why this message stays open and the run ends."""
        if failure is None or not (failure in NOT_TAKEN or failure.startswith("not_asked:")):
            return None
        reason = failure.removeprefix("not_asked:")
        return f"{name}: {self._connections[name].why_not() or reason}"

    def clock(self) -> float:
        return time.perf_counter() - sum(item.waited for item in self._connections.values())


@contextmanager
def _alone(plan: ComparisonPlan, folder: Path, log: Path, *, real: bool) -> Iterator[None]:
    """The only process of this run, in the only folder of this plan."""
    ledgers = [_ledger_of(folder, one) for one in plan.candidates]
    with only_one(folder):
        for file in (log, *ledgers):
            cut_torn_end(file)
        if log.exists() and not log.stat().st_size:
            log.unlink()  # Not even its first line was finished.
        if log.exists():
            header = json.loads(saved_lines(log)[0])
            if header.get("configuration") != _configuration(plan):
                raise OtherRunError("This log belongs to other code or to another plan")
        known = real and runs_here(plan, folder)
        if not (known or log.exists() or any(map(has_asked, ledgers))):
            for ledger in ledgers:
                begin(ledger)
        for ledger in ledgers:
            Ledger(ledger)  # Refuses a run whose counts are gone.
        if real and not known:
            note_the_folder(plan, folder)
        yield


def _configuration(plan: ComparisonPlan) -> str:
    """The plan, what a model is told, and all code that can change a result."""
    code = hashlib.sha256(prompt_fingerprint().encode())
    for name in (*MEASURED_CODE, *MORE_CODE):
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
) -> str:
    """``external`` and ``sealed``: only for the protected messages, which have their own lock."""
    if instead is None:
        check_approval(plan)
    if plan.dataset == "protected":
        folder = _outside(folder)
    dataset = dataset_of(plan, external=external, sealed=sealed)
    names = _names((example.id, example.text) for example in dataset.examples)
    source = Source.LIVE_MODEL if instead is None else Source.STAND_IN
    log = folder / "results.jsonl"
    with _alone(plan, folder, log, real=instead is None):
        connections = connect(plan, keys, folder, names=names, instead=instead, sleep=sleep)
        pace = _Pace(plan, connections, sleep)
        try:
            await run(
                dataset,
                [Approach(name, source, reader_for(item)) for name, item in connections.items()],
                log=log,
                before_each=pace.before_each,
                left_open=lambda result: pace.left_open(result.approach, result.failure),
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
    read = {(item.approach, item.example_id) for item in results}
    still_open = {
        one.name: [e.id for e in dataset.examples if (one.name, e.id) not in read]
        for one in plan.candidates
    }
    try:
        compared = await side_by_side(
            dataset.examples,
            results,
            prices={
                one.name: one.price_for_scores
                for one in plan.candidates
                if one.price_for_scores is not None
            },
        )
    except NothingToCompareError as nothing:
        compared = {"side_by_side": None, "why": str(nothing)}
    return {
        # Only then the numbers below are the result of the plan.
        "complete": not any(still_open.values()),
        "still_open": still_open,
        "run": header,
        "plan": plan.model_dump(mode="json"),
        "origin_of_the_messages": _origin(dataset),
        "use_of_the_whole_run": _use_of(plan, folder),
        **compared,
    }


def _use_of(plan: ComparisonPlan, folder: Path) -> dict[str, Any]:
    """From what was written down for each request, also for repeated and for failed ones."""
    return {one.name: summary(one, Ledger(_ledger_of(folder, one))) for one in plan.candidates}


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
                one.provider,
                lambda text: json.dumps(answer_like_rules(text), ensure_ascii=False),
                limits=invented_limits(one),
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


def _without_words(reading: MessageReading | None) -> dict[str, Any] | None:
    """What was read, by its place in the cleaned message. The words stay in their folder."""
    if reading is None:
        return None
    return {
        "complete": reading.complete,
        "claims": [
            claim.model_dump(mode="json", include={"kind", "certainty", "start", "amount_minor"})
            | {"end": claim.end, "payment_reference": claim.payment_reference}
            for claim in reading.claims
        ],
    }


async def play_external(
    plan: ComparisonPlan,
    folder: Path,
    keys: Mapping[str, SecretStr | None],
    *,
    external: Path,
    sealed: Mapping[str, Any],
    instead: Mapping[str, httpx2.AsyncBaseTransport] | None = None,
    sleep: Callable[[float], None] = time.sleep,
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
    log = folder / "noticed.jsonl"
    with _alone(plan, folder, log, real=instead is None):
        connections = connect(plan, keys, folder, names=names, instead=instead, sleep=sleep)
        pace, done = _Pace(plan, connections, sleep), set()
        if log.exists():
            lines = map(json.loads, saved_lines(log)[1:])
            done = {(item["candidate"], item["message"]) for item in lines}
        else:
            log.write_text(json.dumps({"configuration": _configuration(plan)}) + "\n", "utf-8")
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
                if (left := pace.left_open(name, attempt.failure)) is not None:
                    return f"stopped: {left}"
                line = {
                    "candidate": name,
                    "message": message,
                    "noticed": noticed_in(attempt.reading).value,
                    "reading": _without_words(attempt.reading),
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
    header, *lines = map(json.loads, saved_lines(folder / "noticed.jsonl"))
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
    return {
        "complete": all(item["asked"] == item["of"] for item in found.values()),
        "run": header,
        "plan": plan.model_dump(mode="json"),
        "use_of_the_whole_run": _use_of(plan, folder),
        "side_by_side": found,
    }
