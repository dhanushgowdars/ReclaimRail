"""Keeps the mode of each AI part, refuses what has no gate, and sends a bad reader back.

``ModeStore`` says what has to be kept, ``ModesInMemory`` is for tests. When the store cannot be
read, the part is off: the product then runs on its rules, as it does today.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from app.domain.customer_messages.ai_modes import (
    AIMode,
    AIPart,
    AnswerFate,
    DemotionRule,
    Gate,
    GatePass,
    ModeRefusal,
    PartMode,
    lower_of,
    missing_gates,
    refusal_of,
)

LOGGER = logging.getLogger("reclaimrail.ai-modes")
TOO_MANY_REFUSED = "too_many_answers_refused"


@dataclass(frozen=True, slots=True)
class AnswerRecord:
    """What became of one answer. No words of the customer and none of the model."""

    call_id: str
    account_id: str
    part: AIPart
    # The mode, and its version, when the call began.
    mode: AIMode
    mode_version: int
    fate: AnswerFate
    reason: str | None
    answered_at: datetime


class ModeStore(Protocol):
    """With a table: one transaction that locks the row of the mode, from ``add_answer`` to
    ``save``. Else two workers that each add a refused answer may not see each other's."""

    async def get(self, account_id: str, part: AIPart) -> PartMode | None: ...

    async def save(self, mode: PartMode) -> bool:
        """False: the stored version is not the one before."""
        ...

    async def add_answer(self, answer: AnswerRecord) -> bool:
        """False: this call is recorded already."""
        ...

    async def latest_with_effect(
        self, account_id: str, part: AIPart, *, since_version: int, limit: int
    ) -> tuple[AnswerFate, ...]:
        """Answers that came, no missing ones, of calls that began in a mode with an effect, at this
        version of the mode or later. The newest first."""
        ...


class ModesInMemory:
    def __init__(self) -> None:
        self.modes: dict[tuple[str, AIPart], PartMode] = {}
        self.answers: list[AnswerRecord] = []

    async def get(self, account_id: str, part: AIPart) -> PartMode | None:
        return self.modes.get((account_id, part))

    async def save(self, mode: PartMode) -> bool:
        key = (mode.account_id, mode.part)
        stored = self.modes.get(key)
        if (stored.version if stored is not None else 0) != mode.version - 1:
            return False
        self.modes[key] = mode
        return True

    async def add_answer(self, answer: AnswerRecord) -> bool:
        if any(item.call_id == answer.call_id for item in self.answers):
            return False
        self.answers.append(answer)
        return True

    async def latest_with_effect(
        self, account_id: str, part: AIPart, *, since_version: int, limit: int
    ) -> tuple[AnswerFate, ...]:
        found = [
            item
            for item in self.answers
            if (item.account_id, item.part) == (account_id, part)
            and item.mode.adds_care
            and item.mode_version >= since_version
            and item.fate is not AnswerFate.NO_ANSWER
        ]
        newest = sorted(found, key=lambda item: item.answered_at, reverse=True)
        return tuple(item.fate for item in newest[:limit])


Gates = Callable[[AIPart], Sequence[GatePass]]


def no_gate_has_passed(_: AIPart) -> Sequence[GatePass]:
    """The state today. No setting and no request changes it: a result has to be added in code."""
    return ()


@dataclass(frozen=True, slots=True)
class ReaderMode:
    mode: AIMode
    # Why it is off, for the person who asks. None while it runs.
    why_off: str | None = None
    # Of the stored mode. 0: nobody chose one.
    version: int = 0


class ModeRefusedError(RuntimeError):
    def __init__(self, refusal: ModeRefusal, missing: tuple[Gate, ...]) -> None:
        super().__init__(f"{refusal.value}: {', '.join(missing)}" if missing else refusal.value)
        self.refusal, self.missing = refusal, missing


class ModeConflictError(RuntimeError):
    """Somebody else changed the mode in the meantime."""


class AIModes:
    def __init__(
        self,
        store: ModeStore,
        *,
        ceiling: AIMode = AIMode.OFF,
        gates: Gates = no_gate_has_passed,
        rule: DemotionRule | None = None,
    ) -> None:
        self._store, self._ceiling, self._gates = store, ceiling, gates
        self._rule = rule or DemotionRule()

    async def current(self, account_id: str, part: AIPart, *, reader_version: str) -> PartMode:
        """The mode that holds now. Whatever is missing, unreadable or for another reader is off."""
        try:
            stored = await self._store.get(account_id, part)
        except Exception as error:
            LOGGER.error("The mode of %s cannot be read: %s", part, type(error).__name__)
            stored = None
        if stored is None:
            return PartMode(account_id, part)
        return replace(stored, mode=self._in_force(stored, reader_version=reader_version))

    def _in_force(self, stored: PartMode, *, reader_version: str) -> AIMode:
        mode = lower_of(self._ceiling, stored.mode)
        if mode is not AIMode.OFF and (
            stored.reader_version != reader_version
            # Asked again each time: a gate that was taken back ends the mode with it.
            # What was sent back has no effect, in no mode, until a person has looked.
            or (mode.adds_care and stored.open_notice is not None)
            or missing_gates(
                mode,
                part=stored.part,
                reader_version=reader_version,
                passed=self._gates(stored.part),
            )
        ):
            return AIMode.OFF
        return mode

    async def of_the_message_reader(self, account_id: str, *, reader_version: str) -> AIMode:
        """The mode of the comparison beside the rules. The page that shows the modes asks here."""
        return (await self.message_reader(account_id, reader_version=reader_version)).mode

    async def message_reader(self, account_id: str, *, reader_version: str) -> ReaderMode:
        """The same, and why it is off. The reader itself asks here.

        While nobody chose a mode for this shop the setting alone switches saved answers on. A
        reader that asks a provider needs more: a person who chose it for this shop, and the gate.
        Every other part is always off without a choice. "Nobody chose" and "nobody can say" are not
        the same: a mode that cannot be read is off.
        """
        try:
            stored = await self._store.get(account_id, AIPart.MESSAGE_READER)
        except Exception as error:
            LOGGER.error(
                "The mode of %s cannot be read: %s", AIPart.MESSAGE_READER, type(error).__name__
            )
            return ReaderMode(AIMode.OFF, "mode_cannot_be_read")
        if stored is None:
            if self._ceiling.asks_a_provider:
                return ReaderMode(AIMode.OFF, "no_mode_chosen_for_this_shop")
            return ReaderMode(self._ceiling)
        held = self._in_force(stored, reader_version=reader_version)
        # Saved answers were allowed, and this reader would ask a provider.
        if held is not AIMode.OFF and held.asks_a_provider == self._ceiling.asks_a_provider:
            return ReaderMode(held, version=stored.version)
        wanted = lower_of(self._ceiling, stored.mode)
        missing = missing_gates(
            wanted,
            part=AIPart.MESSAGE_READER,
            reader_version=reader_version,
            passed=self._gates(AIPart.MESSAGE_READER),
        )
        if missing and stored.reader_version == reader_version:
            return ReaderMode(AIMode.OFF, f"gate_missing:{missing[0].value}")
        # Switched off by a person, or allowed for another version than this one.
        return ReaderMode(AIMode.OFF, "switched_off_for_this_shop")

    async def set_mode(
        self,
        account_id: str,
        part: AIPart,
        to: AIMode,
        *,
        reader_version: str,
        expected_version: int,
        by: str,
        reason: str,
        now: datetime,
    ) -> PartMode:
        """A person moves one part. No other part moves with it."""
        if not (by.strip() and reason.strip()):
            raise ValueError("A change names the person and the reason")
        stored = await self._store.get(account_id, part) or PartMode(account_id, part)
        if stored.version != expected_version:
            raise ModeConflictError("The mode is not the one that the person saw")
        refused = refusal_of(stored, to, reader_version=reader_version, passed=self._gates(part))
        if refused is not None:
            raise ModeRefusedError(*refused)
        changed = replace(
            stored,
            mode=to,
            reader_version=reader_version,
            changed_at=now,
            changed_by=by,
            reason=reason,
            version=stored.version + 1,
        )
        if not await self._store.save(changed):
            raise ModeConflictError("The mode is not the one that the person saw")
        return changed

    async def close_notice(
        self, account_id: str, part: AIPart, *, expected_version: int, by: str, now: datetime
    ) -> PartMode:
        """A person has looked at why the part went back. The mode stays where it is."""
        if not by.strip():
            raise ValueError("A change names the person")
        stored = await self._store.get(account_id, part)
        if stored is None or stored.version != expected_version or stored.open_notice is None:
            raise ModeConflictError("There is no such notice")
        changed = replace(
            stored,
            open_notice=None,
            changed_at=now,
            changed_by=by,
            reason="notice_was_read",
            version=stored.version + 1,
        )
        if not await self._store.save(changed):
            raise ModeConflictError("The mode is not the one that the person saw")
        return changed

    async def answered(self, answer: AnswerRecord) -> PartMode | None:
        """Keep what became of an answer. Returns the new mode when the part went back to shadow.

        The rule is looked at after every answer, also one that is recorded already: a crash after
        the last refused one must not leave the part in live or in assist.
        """
        await self._store.add_answer(answer)
        for _ in range(3):
            stored = await self._store.get(answer.account_id, answer.part)
            if stored is None or not stored.mode.adds_care:
                return None
            latest = await self._store.latest_with_effect(
                answer.account_id,
                answer.part,
                since_version=stored.version,
                limit=self._rule.window,
            )
            if not self._rule.exceeded(latest):
                return None
            changed = replace(
                stored,
                mode=AIMode.SHADOW,
                changed_at=answer.answered_at,
                changed_by="system",
                reason=TOO_MANY_REFUSED,
                open_notice=TOO_MANY_REFUSED,
                version=stored.version + 1,
            )
            if await self._store.save(changed):
                return changed
        raise ModeConflictError("The mode keeps changing")

    async def may_count(
        self,
        account_id: str,
        part: AIPart,
        *,
        reader_version: str,
        began: PartMode | ReaderMode,
    ) -> bool:
        """Asked again just before an answer has an effect: the part may have been moved since."""
        now = await self.current(account_id, part, reader_version=reader_version)
        return now.mode.adds_care and (now.mode, now.version) == (began.mode, began.version)
