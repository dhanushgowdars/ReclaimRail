"""The one way in which a part of the AI asks a provider in the shadow (AR-17).

It began with the reader of messages. The parts for payments use the same gates, limits, circuits
and connections, so that no part has a way out of its own.

**No request can leave today.** A request needs a passed gate for exactly this part and reader, and
none has passed. ``gates`` is a parameter of the code: no setting, variable, table or request
reaches it. It is asked twice, when the question is counted and again directly before the request.

A part for payments never gets the connection itself. It gets a `OneQuestion`, which

1. asks for the mode of the shop, the circuit of the provider and every limit, and counts;
2. asks once, with no transaction open;
3. corrects the count and notes how the provider did.

All parts share one count for each purchase, shop and provider. A second part never adds to what
may be spent on a day. The same question is asked at most once on a UTC day, also after a crash.
"""

import asyncio
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

import httpx2
from pydantic import SecretStr
from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.customer_message import AIProviderCircuit
from app.domain.customer_messages.ai_modes import AIMode, AIPart, Gate, PartMode, missing_gates
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProviderError,
)
from app.integrations.structured_output import (
    GeminiTransport,
    StructuredAnswer,
    StructuredTransport,
    groq_transport,
)
from app.services.customer_message_ai_modes import (
    AIModes,
    Gates,
    ModeStore,
    no_gate_has_passed,
)
from app.services.customer_message_limits import (
    MessageLimits,
    Use,
    ai_uses,
    correct_tokens,
    take,
)
from app.services.customer_message_readers import NotAskedError
from app.services.payment_promise_store import StoredModes, without_long_waits

LOGGER = logging.getLogger("reclaimrail.provider-requests")
SessionFactory = async_sessionmaker[AsyncSession]
Clock = Callable[[], datetime]


# --- The connection. ------------------------------------------------------------------------------

# As it was measured (docs/product/MESSAGE-EVALUATION.md). Other models may not know the field.
MEASURED_EFFORT: Final = {"openai/gpt-oss-120b": "medium"}
# The stored results of December 2026 have this room for an answer and do not name it. So it is a
# fixed number and never the default of a setting: an old name must not stand for a new reader.
ROOM_WITHOUT_A_NAME: Final = 2_048


def variant_of(
    provider: str, model: str, *, max_output_tokens: int, thinking: str | None = None
) -> str | None:
    """How a model is asked otherwise than in those results: thinking, and room for the answer.

    It is part of a reader's version, and a gate is passed for one version. So whoever changes one
    of them closes the gate.
    """
    usual = MEASURED_EFFORT.get(model) if provider == "groq" else None
    parts = [thinking] if thinking is not None and thinking != usual else []
    parts += [str(max_output_tokens)] if max_output_tokens != ROOM_WITHOUT_A_NAME else []
    return ":".join(parts) or None


def connection_to(
    provider: str | None,
    model: str | None,
    keys: Mapping[str, SecretStr | None],
    *,
    max_output_tokens: int,
    timeout_seconds: float,
    thinking: str | None = None,
    http: httpx2.AsyncBaseTransport | None = None,
) -> StructuredTransport:
    """Building it asks nobody. ``thinking`` is for a comparison: the product names no level.
    ``http`` is for tests."""
    secret = keys.get(provider or "")
    if provider is None or model is None or secret is None:
        raise ValueError("A provider, its model and its key are needed")
    variant = variant_of(provider, model, max_output_tokens=max_output_tokens, thinking=thinking)
    if provider == "gemini":
        return GeminiTransport(
            api_key=secret.get_secret_value(),
            model_name=model,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
            thinking_level=thinking,
            transport=http,
            variant=variant,
        )
    if provider != "groq":
        raise ValueError("There is no connection to this provider")
    return groq_transport(
        api_key=secret.get_secret_value(),
        model_name=model,
        max_output_tokens=max_output_tokens,
        timeout_seconds=timeout_seconds,
        reasoning_effort=thinking or MEASURED_EFFORT.get(model),
        transport=http,
        variant=variant,
    )


# --- The gate. ------------------------------------------------------------------------------------


def refuse_without_gate(part: AIPart, version: str, gates: Gates) -> None:
    """The last look before a request, whoever asks and however old the question is."""
    missing = missing_gates(AIMode.SHADOW, part=part, reader_version=version, passed=gates(part))
    if missing:
        raise NotAskedError(missing[0].value)


# --- What a failure means, and when a provider rests. ---------------------------------------------


class FailureClass(StrEnum):
    # It may work a little later.
    PASSING = "passing"
    # The provider wants us to wait.
    QUOTA = "quota"
    # Waiting does not help; an operator has to do something.
    OPERATOR = "operator"
    # The provider works, but this answer cannot be used. Asking again only costs money.
    ANSWER = "answer"


_FAILURES: Final = {
    "provider_timeout": FailureClass.PASSING,
    "reader_failed:TimeoutError": FailureClass.PASSING,
    "provider_transient_provider": FailureClass.PASSING,
    "provider_quota_exhausted": FailureClass.QUOTA,
    "provider_access_denied": FailureClass.OPERATOR,
    "provider_configuration": FailureClass.OPERATOR,
}


def classify_failure(failure: str) -> FailureClass:
    return _FAILURES.get(failure, FailureClass.ANSWER)


def _failure_of(error: Exception) -> tuple[str, float | None]:
    """The kind of it, never the provider's own words, and how long it asked us to wait."""
    if isinstance(error, EvidenceInvestigatorProviderError):
        malformed = error.kind is EvidenceInvestigatorFailureKind.MALFORMED_RESPONSE
        limits = error.rate_limit_metadata
        return (
            "malformed_answer" if malformed else f"provider_{error.kind.value}",
            limits.retry_after_seconds if limits is not None else None,
        )
    if isinstance(error, TimeoutError):
        return "provider_timeout", None
    return f"reader_failed:{type(error).__name__}"[:200], None


@dataclass(frozen=True, slots=True)
class PausePolicy:
    """Start values."""

    retry_base: timedelta = timedelta(seconds=30)
    retry_max: timedelta = timedelta(minutes=15)
    # So many failures in a row, and nobody asks this provider for a while.
    failures_until_pause: int = 3
    # The provider says "no quota" and names no time, or refuses the key.
    long_pause: timedelta = timedelta(hours=1)


async def resting(
    session: AsyncSession, provider: str, *, at: datetime
) -> tuple[datetime, str] | None:
    """Until when nobody asks this provider, and why."""
    circuit = await session.get(AIProviderCircuit, provider)
    if circuit is None or circuit.open_until is None or circuit.open_until <= at:
        return None
    return circuit.open_until, f"provider_resting:{circuit.reason}"[:200]


async def provider_answered(session: AsyncSession, provider: str, *, at: datetime) -> None:
    await session.execute(
        update(AIProviderCircuit)
        .where(AIProviderCircuit.provider == provider)
        .values(failures=0, open_until=None, reason=None, needs_operator=False, updated_at=at),
    )


async def provider_failed(
    session: AsyncSession,
    provider: str,
    *,
    failure: str,
    retry_after: float | None,
    policy: PausePolicy,
    at: datetime,
) -> None:
    kind = classify_failure(failure)
    circuit = AIProviderCircuit
    failures = await session.scalar(
        insert(circuit)
        .values(provider=provider, failures=1, needs_operator=False, updated_at=at)
        .on_conflict_do_update(
            index_elements=[circuit.provider],
            set_={"failures": circuit.failures + 1, "updated_at": at},
        )
        .returning(circuit.failures),
    )
    assert failures is not None
    rest: timedelta | None = None
    if kind is FailureClass.OPERATOR:
        rest = policy.long_pause
    elif kind is FailureClass.QUOTA:
        rest = timedelta(seconds=retry_after) if retry_after is not None else policy.long_pause
    elif failures >= policy.failures_until_pause:
        # A cap on the exponent as well: after days of failures the number would be huge.
        doubled = min(failures - policy.failures_until_pause, 10)
        rest = min(policy.retry_max, policy.retry_base * 2.0**doubled)
    if rest is not None:
        await session.execute(
            update(circuit)
            .where(circuit.provider == provider)
            .values(
                # Never shorter than another worker found out in the meantime.
                open_until=func.greatest(func.coalesce(circuit.open_until, at), at + rest),
                reason=failure,
                needs_operator=kind is FailureClass.OPERATOR,
            ),
        )


# --- One question of a part for payments. ---------------------------------------------------------

SECONDS_TO_SETTLE: Final = 5.0
OFF_HERE: Final = "off_for_this_shop"


@dataclass(frozen=True, slots=True)
class Desk:
    """Who would be asked, for which part. It hands out questions, never the connection."""

    part: AIPart
    # Provider, model and instructions. A mode and a gate are given to exactly this.
    version: str
    _connection: StructuredTransport = field(repr=False)
    limits: MessageLimits
    max_output_tokens: int
    seconds: float
    gates: Gates = no_gate_has_passed
    # A table in the product. Tests may bring a store of their own.
    modes: Callable[[AsyncSession], ModeStore] = StoredModes

    def missing(self) -> tuple[Gate, ...]:
        return missing_gates(
            AIMode.SHADOW,
            part=self.part,
            reader_version=self.version,
            passed=self.gates(self.part),
        )

    async def mode_at(self, session: AsyncSession, account_id: str) -> PartMode:
        """What this shop allows now. Off without a choice, a gate, or an answer of the table."""
        return await AIModes(self.modes(session), ceiling=AIMode.SHADOW, gates=self.gates).current(
            account_id, self.part, reader_version=self.version
        )

    def question(
        self,
        sessions: SessionFactory,
        *,
        account_id: str,
        purchase_id: UUID,
        # What it is about, for example one diagnosis. Asked once a day.
        about: UUID,
        clock: Clock,
        seconds: float | None = None,
    ) -> "OneQuestion":
        return OneQuestion(
            self,
            sessions,
            account_id=account_id,
            purchase_id=purchase_id,
            about=about,
            clock=clock,
            seconds=self.seconds if seconds is None else min(seconds, self.seconds),
        )


class OneQuestion:
    """A ``StructuredTransport`` for exactly one request. Afterwards it says what happened."""

    def __init__(
        self,
        desk: Desk,
        sessions: SessionFactory,
        *,
        account_id: str,
        purchase_id: UUID,
        about: UUID,
        clock: Clock,
        seconds: float,
    ) -> None:
        self.provider_name = desk._connection.provider_name
        self.model_name = desk._connection.model_name
        self._desk, self._sessions, self._clock, self._seconds = desk, sessions, clock, seconds
        self._account_id, self._purchase_id, self._about = account_id, purchase_id, about
        self._used = False
        self._answer: StructuredAnswer | None = None
        self._retry_after: float | None = None
        # Whether a request really began to leave.
        self.sent = False
        # Why it stayed here. It names a gate, a mode or a limit.
        self.refused: str | None = None
        self.failure: str | None = None
        # Of the stored mode under which it was asked.
        self.mode_version = 0

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        if self._used:
            raise NotAskedError("asked_already")
        self._used = True
        # On the careful side. The whole answer that is allowed is part of it.
        text = len(instruction) + len(prompt) + len(json.dumps(dict(schema)))
        reserved, began = text // 2 + 100 + self._desk.max_output_tokens, self._clock()
        try:
            self.refused = await self._count(reserved, at=began)
        except Exception as error:  # noqa: BLE001 - what cannot be counted is not asked
            self.refused = f"cannot_be_counted:{type(error).__name__}"
        if self.refused is not None:
            raise NotAskedError(self.refused)
        try:
            refuse_without_gate(self._desk.part, self._desk.version, self._desk.gates)
        except NotAskedError as error:
            self.refused = str(error)
            raise
        self.sent = True
        try:
            async with asyncio.timeout(self._seconds):
                answer = self._answer = await self._desk._connection.ask(
                    instruction=instruction, prompt=prompt, schema=schema
                )
        except asyncio.CancelledError:
            self.failure = "provider_timeout"
            raise
        except Exception as error:
            self.failure, self._retry_after = _failure_of(error)
            raise
        finally:
            await self._settle(reserved, began=began)
        return answer

    async def _count(self, tokens: int, *, at: datetime) -> str | None:
        """Why it may not be asked. None: it is counted against every limit."""
        desk = self._desk
        async with self._sessions.begin() as session:
            async with without_long_waits(session):
                mode = await desk.mode_at(session, self._account_id)
            if mode.mode is not AIMode.SHADOW:
                missing = desk.missing()
                return f"gate_missing:{missing[0].value}" if missing else OFF_HERE
            if (rest := await resting(session, self.provider_name, at=at)) is not None:
                return rest[1]
            over = await take(
                session,
                (
                    # Two workers, or one that died in between, do not ask the same thing twice.
                    Use("purchase", f"{desk.part.value}:{self._about}", "ai_calls", 1),
                    *ai_uses(
                        desk.limits,
                        purchase_id=self._purchase_id,
                        account_id=self._account_id,
                        provider=self.provider_name,
                        tokens=tokens,
                    ),
                ),
                at=at,
            )
            self.mode_version = mode.version
            return f"limit_reached:{over.name}" if over is not None else None

    async def _settle(self, reserved: int, *, began: datetime) -> None:
        """If this cannot be kept, the full reservation stays counted."""
        answer, provider, at = self._answer, self.provider_name, self._clock()
        try:
            async with asyncio.timeout(SECONDS_TO_SETTLE), self._sessions.begin() as session:
                if (
                    answer is not None
                    and answer.input_tokens is not None
                    and answer.output_tokens is not None
                ):
                    await correct_tokens(
                        session,
                        account_id=self._account_id,
                        provider=provider,
                        reserved=reserved,
                        used=answer.input_tokens + answer.output_tokens,
                        taken_at=began,
                    )
                if self.failure is None or classify_failure(self.failure) is FailureClass.ANSWER:
                    await provider_answered(session, provider, at=at)
                else:
                    await provider_failed(
                        session,
                        provider,
                        failure=self.failure,
                        retry_after=self._retry_after,
                        policy=PausePolicy(),
                        at=at,
                    )
        except Exception as error:  # noqa: BLE001 - the answer itself is not to blame
            LOGGER.error("The use of a provider was not corrected: %s", type(error).__name__)
