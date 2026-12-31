"""Two AI readers behind the interface of the written rules, and one safe way to run any reader.

- ``SingleCallReader``: the default candidate. One request with the message alone, one answer.
  It never sees our records, so it cannot mix them with what the customer says.
- ``StepByStepReader``: the existing read-only investigator with the same question, for messages
  where stored evidence matters. It also gets our records, may look up more, and says what it
  concludes. Its conclusions are compared with the claim checker and never used.

Both return what the customer says. Neither can act: the caller compares every claim with stored
evidence and can only add caution (``claims.with_added_caution``).
"""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Final, TypeVar
from uuid import UUID

from pydantic import ValidationError

from app.domain.customer_messages.claims import (
    EvidenceLookup,
    InvalidReadingError,
    MessageReader,
    MessageReading,
    ReadingMeter,
    ReadingRequest,
    validate_reading,
)
from app.domain.customer_messages.model_output import (
    ANSWER_SCHEMA,
    CONCLUDING,
    INSTRUCTION,
    INVESTIGATED_SCHEMA,
    PROMPT_VERSION,
    MalformedAnswerError,
    ModelAnswer,
    NotRedactedError,
    parse_answer,
    parse_investigation,
    prompt_for,
    request_for_investigator,
    to_reading,
)
from app.domain.investigation import (
    InvestigationToolObservation,
    InvestigationTurnAction,
    InvestigatorTurn,
)
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProvider,
    EvidenceInvestigatorProviderError,
    EvidenceInvestigatorProviderReason,
    InvestigatorTask,
)
from app.integrations.structured_output import StructuredTransport
from app.services.recovery_investigation_tools import (
    InvestigationToolRejectedError,
    public_tool_catalog,
)

MAXIMUM_READER_LOOKUPS: Final = 6
MAXIMUM_READER_TOKENS: Final = 24_000
MAXIMUM_VERSION_LENGTH: Final = 64  # The column that keeps it.
RETRY_DELAY_SECONDS: Final = 1.0
NO_CASE: Final = UUID(int=0)
# Only in a comparison: more room could have helped. It means the same as "malformed_answer".
CUT_OFF: Final = "malformed_answer:cut_off"

Sleep = Callable[[float], Awaitable[None]]
Answer = TypeVar("Answer")


class ReaderLimitError(RuntimeError):
    """The reader used up its lookups or tokens."""


class NotAskedError(RuntimeError):
    """This request may not leave. The reason names a gate, never a word of the message."""


def _version(provider: str, model: str, variant: str | None = None) -> str:
    version = f"{PROMPT_VERSION.rsplit('-', 1)[-1]}:{provider}:{model}"
    if variant:
        version += f":{variant}"
    if len(version) > MAXIMUM_VERSION_LENGTH:
        raise ValueError("The provider and model name are too long to be stored")
    return version


async def _ask(
    call: Callable[[], Awaitable[Answer]], meter: ReadingMeter, *, retries: int, sleep: Sleep
) -> Answer:
    """Ask, and once more after a short outage. Every request that starts is counted.

    A quota (429), a timeout and a bad answer are not repeated: that only costs time and money.
    """
    while True:
        meter.calls += 1
        try:
            return await call()
        except EvidenceInvestigatorProviderError as error:
            if retries < 1 or error.kind is not EvidenceInvestigatorFailureKind.TRANSIENT_PROVIDER:
                raise
            retries -= 1
            await sleep(RETRY_DELAY_SECONDS)


class SingleCallReader:
    name = "single_call"

    def __init__(
        self, transport: StructuredTransport, *, retries: int = 1, sleep: Sleep = asyncio.sleep
    ) -> None:
        # Named only if the model is asked in another way than the product asks it.
        variant = getattr(transport, "variant", None)
        self.version = _version(transport.provider_name, transport.model_name, variant)
        self._transport, self._retries, self._sleep = transport, retries, sleep

    async def read(self, request: ReadingRequest) -> MessageReading:
        transport, meter = self._transport, request.meter
        meter.provider, meter.requested_model = transport.provider_name, transport.model_name
        prompt = prompt_for(request)
        answer = await _ask(
            lambda: transport.ask(instruction=INSTRUCTION, prompt=prompt, schema=ANSWER_SCHEMA),
            meter,
            retries=self._retries,
            sleep=self._sleep,
        )
        meter.answered(
            served_model=answer.served_model,
            input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
        )
        read = parse_answer(answer.text)
        meter.unread = tuple(sorted({part.reason.value for part in read.unread}))
        return to_reading(request.text, read)


READING_TASK: Final = InvestigatorTask(
    instruction=INSTRUCTION + CONCLUDING,
    opening="Read this customer message without taking action:\n",
    answer_name="report_reading",
    answer_description="Return the final reading of the message. Nothing is executed.",
    answer_schema=INVESTIGATED_SCHEMA,
    parse=lambda arguments: parse_investigation(arguments),
)


class StepByStepReader:
    """The existing investigator, asked to read a message.

    ``new_provider`` builds an adapter with ``READING_TASK``. Each message gets its own, because
    an adapter keeps its conversation.
    """

    name = "step_by_step"

    def __init__(
        self,
        new_provider: Callable[[], EvidenceInvestigatorProvider],
        *,
        provider_name: str,
        model_name: str,
        retries: int = 1,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.version = _version(provider_name, model_name)
        self._new_provider, self._retries, self._sleep = new_provider, retries, sleep
        self._provider_name, self._model_name = provider_name, model_name

    async def read(self, request: ReadingRequest) -> MessageReading:
        meter, provider = request.meter, self._new_provider()
        meter.provider, meter.requested_model = self._provider_name, self._model_name
        # The tools name the case by our internal ID. Without a case the ID is empty, and every
        # lookup answers "unavailable".
        subject = str(request.case_id or NO_CASE)
        fixed = {
            **request_for_investigator(request),
            "case": {"id": subject},
            "tools": public_tool_catalog(),
        }
        observations: list[dict[str, object]] = []
        while True:
            turn_request: dict[str, object] = {
                **fixed,
                "observations": observations,
                "lookups_left": MAXIMUM_READER_LOOKUPS - meter.lookups,
            }
            response = await _ask(
                lambda request=turn_request: provider.next_turn(request),  # type: ignore[misc]
                meter,
                retries=self._retries,
                sleep=self._sleep,
            )
            meter.answered(
                served_model=response.model_name,
                input_tokens=response.input_token_count,
                output_tokens=response.output_token_count,
            )
            if isinstance(response.turn, ModelAnswer):
                return to_reading(request.text, response.turn)
            turn = InvestigatorTurn.model_validate(response.turn)
            if turn.action is not InvestigationTurnAction.CALL_TOOL or turn.tool_name is None:
                raise MalformedAnswerError("The investigator ended without a reading")
            if meter.lookups >= MAXIMUM_READER_LOOKUPS:
                raise ReaderLimitError("lookups")
            if meter.input_tokens + meter.output_tokens > MAXIMUM_READER_TOKENS:
                raise ReaderLimitError("tokens")
            meter.lookups += 1
            observations.append(await self._look_up(request, turn))

    @staticmethod
    async def _look_up(request: ReadingRequest, turn: InvestigatorTurn) -> dict[str, object]:
        name = turn.tool_name or ""
        if request.look_up is None:
            return {
                "tool": name,
                "outcome": "unavailable",
                "evidence_ids": (),
                "payload": {"available": False, "reason": "no_recovery_case"},
            }
        found = await request.look_up(name, turn.tool_arguments or {})
        return {
            "tool": found.tool_name,
            "outcome": found.outcome.value,
            "evidence_ids": found.evidence_ids,
            "payload": found.payload,
        }


class BoundedLookup:
    """A few read-only lookups, and our own record of the evidence they showed."""

    def __init__(self, look_up: EvidenceLookup, *, limit: int = MAXIMUM_READER_LOOKUPS) -> None:
        self._look_up, self._left = look_up, limit
        self.evidence_ids: set[str] = set()

    async def __call__(
        self, tool_name: str, arguments: Mapping[str, object]
    ) -> InvestigationToolObservation:
        if self._left < 1:
            raise InvestigationToolRejectedError("The reader has used all its lookups")
        self._left -= 1
        observation = await self._look_up(tool_name, arguments)
        self.evidence_ids.update(observation.evidence_ids)
        return observation


@dataclass(frozen=True, slots=True)
class ReadingAttempt:
    """What one reader made of one message. Without a reading the rules alone decide."""

    reading: MessageReading | None
    failure: str | None
    latency_ms: int
    meter: ReadingMeter
    # How long the provider asked us to wait, when it said so.
    retry_after: float | None = None

    def receipt(self) -> dict[str, object] | None:
        """Who answered and what it used. None when no provider was involved."""
        if self.meter.provider is None:
            return None
        meter = asdict(self.meter)
        unread = meter.pop("unread")
        return {
            **meter,
            **({"unread": list(unread)} if unread else {}),
            "usage_complete": self.meter.usage_complete,
            "latency_ms": self.latency_ms,
        }


async def attempt_reading(
    reader: MessageReader,
    request: ReadingRequest,
    *,
    timeout: timedelta,
    clock: Callable[[], float] = time.perf_counter,
) -> ReadingAttempt:
    """Run a reader so that nothing it does can stop the caller."""
    began = clock()
    reading: MessageReading | None = None
    failure: str | None = None
    retry_after: float | None = None
    try:
        reading = validate_reading(
            request.text,
            await asyncio.wait_for(reader.read(request), timeout=timeout.total_seconds()),
        )
    except InvalidReadingError:
        failure = "invalid_reading"
    except NotRedactedError:
        failure = "not_redacted"
    except (MalformedAnswerError, ValidationError):
        failure = "malformed_answer"
    except ReaderLimitError as error:
        failure = f"limit_reached:{error}"
    except NotAskedError as error:
        failure = f"not_asked:{error}"
    except EvidenceInvestigatorProviderError as error:
        malformed = error.kind is EvidenceInvestigatorFailureKind.MALFORMED_RESPONSE
        failure = "malformed_answer" if malformed else f"provider_{error.kind.value}"
        if error.reason_code is EvidenceInvestigatorProviderReason.ANSWER_CUT_OFF:
            failure = CUT_OFF
        limits = error.rate_limit_metadata
        retry_after = limits.retry_after_seconds if limits is not None else None
    except Exception as error:
        # Only the kind of failure is kept: a provider's own words may repeat the message.
        failure = f"reader_failed:{type(error).__name__}"[:200]
    return ReadingAttempt(
        reading, failure, round((clock() - began) * 1000), request.meter, retry_after
    )
