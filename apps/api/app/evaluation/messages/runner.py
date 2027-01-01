"""Run the approaches over the same messages and keep one line for every single result.

The log is the only source of the scores: they can be rebuilt from it at any time. An
interrupted run goes on where it stopped, and only with the same code, data and models. Failed
readings stay in, with the rules deciding alone, as in the product.
"""

import hashlib
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from app.domain.customer_messages.baseline import RuleReader, read_by_rules
from app.domain.customer_messages.claims import (
    AssessmentFinding,
    Caution,
    Certainty,
    CheckedClaim,
    ClaimKind,
    ClaimVerdict,
    MessageReader,
    MessageReading,
    ReadingRequest,
    ReviewReason,
    caution_for,
    check_claim,
    review_assessments,
    with_added_caution,
)
from app.domain.customer_messages.model_output import prompt_fingerprint
from app.domain.customer_messages.shadow import ShadowAnswer, shadow_answer
from app.evaluation.messages.dataset import Dataset, Example
from app.evaluation.messages.situations import (
    ACCOUNT_ID,
    CASE_ID,
    PURCHASE_ID,
    READ_AT,
    SENT_AT,
    facts_for,
    lookup_for,
)
from app.services.customer_message_readers import BoundedLookup, attempt_reading

READER_TIMEOUT: Final = timedelta(seconds=30)
APP: Final = Path(__file__).resolve().parents[2]
# Everything that can change a result, apart from the data and the models.
MEASURED_CODE: Final = (
    "domain/customer_messages/baseline.py",
    "domain/customer_messages/claims.py",
    "domain/customer_messages/model_output.py",
    "domain/customer_messages/redaction.py",
    "domain/customer_messages/shadow.py",
    "services/customer_message_readers.py",
    "services/recovery_investigation_tools.py",
    "integrations/structured_output.py",
    "integrations/gemini/evidence_investigator.py",
    "integrations/groq/evidence_investigator.py",
    "evaluation/messages/runner.py",
    "evaluation/messages/situations.py",
)


class Source(StrEnum):
    """Where the answers come from. Only a real model says something about AI."""

    RULES = "rules"
    # Written by us to test the way through the system. Says nothing about any model.
    STAND_IN = "stand_in"
    LIVE_MODEL = "live_model"


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReadClaim(_Record):
    kind: ClaimKind
    certainty: Certainty
    start: int
    end: int
    verdict: ClaimVerdict
    assessment: ClaimVerdict | None
    finding: AssessmentFinding | None
    cited: tuple[str, ...] = ()


class Outcome(_Record):
    contact_stopped: bool
    check_payment: bool
    review: tuple[ReviewReason, ...]


class Result(_Record):
    """One approach and one message. No words of the message are kept."""

    approach: str
    example_id: str
    source: Source
    reader_version: str
    provider: str | None
    requested_model: str | None
    served_model: str | None
    failure: str | None
    abstained: bool
    complete: bool
    claims: tuple[ReadClaim, ...]
    # What this reader alone would lead to.
    alone: Outcome
    # What the product does: the rules first, then only added caution.
    product: Outcome
    latency_ms: int
    calls: int
    lookups: int
    input_tokens: int
    output_tokens: int
    usage_complete: bool
    # Could this reading have settled a language pause? Logs of pilot 1 do not hold it.
    shadow: ShadowAnswer | None = None


@dataclass(frozen=True, slots=True)
class Approach:
    name: str
    source: Source
    reader: MessageReader
    # None: every message. Otherwise only these.
    only: frozenset[str] | None = None

    def reads(self, example: Example) -> bool:
        return self.only is None or example.id in self.only


def rules_approach() -> Approach:
    return Approach(name="rules", source=Source.RULES, reader=RuleReader())


def _outcome(caution: Caution) -> Outcome:
    return Outcome(
        contact_stopped=caution.stop_contact,
        check_payment=caution.check_payment,
        review=caution.review,
    )


def _check(reading: MessageReading | None, example: Example) -> tuple[CheckedClaim, ...]:
    return tuple(
        check_claim(
            claim,
            facts_for(example.situation),
            account_id=ACCOUNT_ID,
            purchase_ids=frozenset({PURCHASE_ID}),
            sent_at=SENT_AT,
            checked_at=READ_AT,
        )
        for claim in (reading.claims if reading is not None else ())
    )


_NO_CAUTION: Final = Caution(stop_contact=False, check_payment=False, review=())


async def read_example(
    approach: Approach,
    example: Example,
    *,
    clock: Callable[[], float] = time.perf_counter,
    timeout: timedelta = READER_TIMEOUT,
) -> Result:
    """The reader sees the text, the time and the evidence. Never the example itself."""
    facts = facts_for(example.situation)
    look_up = BoundedLookup(lookup_for(example.situation))
    attempt = await attempt_reading(
        approach.reader,
        ReadingRequest(
            message_id=CASE_ID,
            text=example.text,
            sent_at=SENT_AT,
            facts=facts,
            look_up=look_up,
            case_id=CASE_ID,
        ),
        timeout=timeout,
        clock=clock,
    )
    reading, meter = attempt.reading, attempt.meter
    checked = _check(reading, example)
    findings = review_assessments(checked, facts, looked_up=look_up.evidence_ids)
    alone = caution_for(reading, checked) if reading is not None else _NO_CAUTION
    by_rules = read_by_rules(example.text)
    rules = caution_for(by_rules, _check(by_rules, example))
    return Result(
        approach=approach.name,
        example_id=example.id,
        source=approach.source,
        reader_version=approach.reader.version,
        provider=meter.provider,
        requested_model=meter.requested_model,
        served_model=meter.served_model,
        failure=attempt.failure,
        abstained=reading is not None and reading.outcome == "abstained",
        complete=reading is not None and reading.complete,
        claims=tuple(
            ReadClaim(
                kind=item.claim.kind,
                certainty=item.claim.certainty,
                start=item.claim.start,
                end=item.claim.end,
                verdict=item.verdict,
                assessment=item.claim.assessment,
                finding=finding,
                cited=item.claim.cited_evidence_ids,
            )
            for item, finding in zip(checked, findings, strict=True)
        ),
        alone=_outcome(alone),
        product=_outcome(
            rules if approach.source is Source.RULES else with_added_caution(rules, alone)
        ),
        latency_ms=attempt.latency_ms,
        calls=meter.calls,
        lookups=meter.lookups,
        input_tokens=meter.input_tokens,
        output_tokens=meter.output_tokens,
        usage_complete=meter.usage_complete,
        shadow=None
        if approach.source is Source.RULES
        else shadow_answer(rules=rules, seen_by_rules=by_rules, reading=reading, checked=checked),
    )


def run_fingerprint(dataset: Dataset, approaches: Sequence[Approach]) -> dict[str, object]:
    """What a log belongs to. Another line of code or another model means another run."""
    code = hashlib.sha256()
    for name in MEASURED_CODE:
        code.update(name.encode() + (APP / name).read_bytes().replace(b"\r\n", b"\n"))
    return {
        "dataset": dataset.version,
        "dataset_sha256": dataset.sha256,
        "code_sha256": code.hexdigest(),
        "prompt_sha256": prompt_fingerprint(),
        "approaches": {
            item.name: f"{item.source.value}/{item.reader.version}" for item in approaches
        },
    }


class OtherRunError(RuntimeError):
    """The log belongs to other code, data or models."""


class StopRunError(RuntimeError):
    """The run must end now. What is in the log stays and can be continued."""


def saved_lines(path: Path) -> list[str]:
    """Every finished line. ``splitlines`` would also cut at letters inside an answer, such as
    U+2028. The last line can be half, if a process died while it wrote."""
    return path.read_text(encoding="utf-8").split("\n")[:-1]


def read_log(path: Path) -> tuple[Mapping[str, object], list[Result]]:
    lines = saved_lines(path)
    results = [Result.model_validate_json(line) for line in lines[1:]]
    if len({(item.approach, item.example_id) for item in results}) != len(results):
        raise ValueError("The log holds a result twice")
    return json.loads(lines[0]), results


async def run(
    dataset: Dataset,
    approaches: Sequence[Approach],
    *,
    log: Path,
    before_each: Callable[[str], None] = lambda approach: None,
    after_each: Callable[[Result], None] = lambda result: None,
    left_open: Callable[[Result], str | None] = lambda result: None,
    clock: Callable[[], float] = time.perf_counter,
    timeout: timedelta = READER_TIMEOUT,
    configuration: str | None = None,
) -> list[Result]:
    """Play every message with every approach, one after the other, and save each result.

    ``before_each`` gets the approach and may raise ``StopRunError`` before a message is
    started, for example when a
    budget is used up. A started message is always finished and counted. ``left_open`` may name a
    reason to end the run without keeping a result, for example when a provider refused because of
    its limits: the message is then read on another day. ``configuration`` names
    settings that are not part of the code, so that a log cannot be continued with others.
    """
    if len({item.name for item in approaches}) != len(approaches):
        raise ValueError("Each approach needs its own name")
    header = run_fingerprint(dataset, approaches)
    if configuration is not None:
        header["configuration"] = configuration
    if log.exists():
        saved, results = read_log(log)
        if saved != header:
            raise OtherRunError("This log belongs to other code, data or models")
    else:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps(header, sort_keys=True) + "\n", encoding="utf-8")
        results = []
    done = {(item.approach, item.example_id) for item in results}
    with log.open("a", encoding="utf-8") as file:
        for example in dataset.examples:
            for approach in approaches:
                if (approach.name, example.id) in done or approach.source is Source.RULES:
                    continue
                if not approach.reads(example):
                    continue
                before_each(approach.name)
                result = await read_example(approach, example, clock=clock, timeout=timeout)
                if (reason := left_open(result)) is not None:
                    raise StopRunError(reason)
                file.write(result.model_dump_json() + "\n")
                file.flush()
                results.append(result)
                after_each(result)
        # Rules cost nothing and never stop a run, so they are written together at the end.
        for approach in approaches:
            for example in dataset.examples:
                if approach.source is Source.RULES and (approach.name, example.id) not in done:
                    result = await read_example(approach, example, clock=clock)
                    file.write(result.model_dump_json() + "\n")
                    results.append(result)
    return results
