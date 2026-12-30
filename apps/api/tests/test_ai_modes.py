"""Off, recorded, shadow and live for each AI part. Live stays out of reach until its gates pass."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.domain.customer_messages.ai_modes import (
    AIMode,
    AIPart,
    AnswerFate,
    DemotionRule,
    Gate,
    GatePass,
    ModeRefusal,
    PartMode,
    fate_of,
    lower_of,
)
from app.services.customer_message_ai_modes import (
    TOO_MANY_REFUSED,
    AIModes,
    AnswerRecord,
    ModeConflictError,
    ModeRefusedError,
    ModesInMemory,
    no_gate_has_passed,
)

NOW = datetime(2026, 12, 28, 6, 0, tzinfo=UTC)
SHOP, VERSION = "acc_modes", "v2:recorded:one"
READER = AIPart.MESSAGE_READER


def passes(*gates: Gate, part: AIPart = READER, version: str = VERSION) -> tuple[GatePass, ...]:
    """Stand-ins. In the product no gate has passed."""
    return tuple(GatePass(gate, part, version, "a test", "a test", NOW) for gate in gates)


@dataclass
class Desk:
    store: ModesInMemory = field(default_factory=ModesInMemory)
    passed: Sequence[GatePass] = ()
    ceiling: AIMode = AIMode.LIVE
    rule: DemotionRule = field(default_factory=DemotionRule)
    minute: int = 0

    @property
    def modes(self) -> AIModes:
        return AIModes(
            self.store, ceiling=self.ceiling, gates=lambda _: self.passed, rule=self.rule
        )

    async def move(self, to: AIMode, *, part: AIPart = READER, version: str = VERSION) -> PartMode:
        stored = await self.store.get(SHOP, part)
        return await self.modes.set_mode(
            SHOP,
            part,
            to,
            reader_version=version,
            expected_version=stored.version if stored else 0,
            by="asha",
            reason="a test",
            now=NOW,
        )

    async def go_live(self) -> PartMode:
        self.passed = passes(*Gate)
        await self.move(AIMode.SHADOW)
        return await self.move(AIMode.LIVE)

    async def answer(
        self, fate: AnswerFate, *, began: PartMode | None = None, call_id: str | None = None
    ) -> PartMode | None:
        self.minute += 1
        began = began or await self.modes.current(SHOP, READER, reader_version=VERSION)
        return await self.modes.answered(
            AnswerRecord(
                call_id or uuid4().hex,
                SHOP,
                READER,
                began.mode,
                began.version,
                fate,
                None,
                NOW + timedelta(minutes=self.minute),
            )
        )

    async def mode(self, part: AIPart = READER, version: str = VERSION) -> AIMode:
        return (await self.modes.current(SHOP, part, reader_version=version)).mode


@pytest.fixture
def desk() -> Desk:
    return Desk()


# --- Switching. --------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_every_part_is_off_until_a_person_moves_it(desk: Desk) -> None:
    for part in AIPart:
        assert await desk.mode(part) is AIMode.OFF


@pytest.mark.asyncio
async def test_each_part_moves_alone(desk: Desk) -> None:
    await desk.move(AIMode.RECORDED, part=AIPart.PROMISE_READER)
    assert await desk.mode(AIPart.PROMISE_READER) is AIMode.RECORDED
    for part in set(AIPart) - {AIPart.PROMISE_READER}:
        assert await desk.mode(part) is AIMode.OFF


@pytest.mark.asyncio
async def test_today_nothing_can_be_switched_to_live() -> None:
    """The product as it is: no gate has passed, whatever mode the part has."""
    store = ModesInMemory()
    for stored in AIMode:
        store.modes[SHOP, READER] = PartMode(SHOP, READER, stored, VERSION, version=1)
        with pytest.raises(ModeRefusedError) as refused:
            await AIModes(store, ceiling=AIMode.LIVE).set_mode(
                SHOP,
                READER,
                AIMode.LIVE,
                reader_version=VERSION,
                expected_version=1,
                by="asha",
                reason="please",
                now=NOW,
            )
        assert refused.value.refusal is ModeRefusal.GATES_MISSING
        assert refused.value.missing == tuple(Gate)
        assert store.modes[SHOP, READER].mode is stored
    assert no_gate_has_passed(READER) == ()


@pytest.mark.asyncio
async def test_a_live_row_that_nobody_was_allowed_to_write_is_treated_as_off() -> None:
    store = ModesInMemory()
    store.modes[SHOP, READER] = PartMode(SHOP, READER, AIMode.LIVE, VERSION, version=1)
    found = await AIModes(store, ceiling=AIMode.LIVE).current(SHOP, READER, reader_version=VERSION)
    assert found.mode is AIMode.OFF


@pytest.mark.parametrize("missing", list(Gate))
@pytest.mark.asyncio
async def test_one_missing_gate_is_enough_to_refuse_live(desk: Desk, missing: Gate) -> None:
    desk.passed = passes(*Gate)
    await desk.move(AIMode.SHADOW)
    desk.passed = passes(*(gate for gate in Gate if gate is not missing))
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.LIVE)
    assert refused.value.missing == (missing,)


@pytest.mark.parametrize(
    "passed",
    [
        passes(*Gate, part=AIPart.PROMISE_READER),
        passes(*Gate, version="v3:recorded:one"),
    ],
)
@pytest.mark.asyncio
async def test_a_gate_of_another_part_or_version_does_not_count(
    desk: Desk, passed: tuple[GatePass, ...]
) -> None:
    desk.passed = passes(*Gate)
    await desk.move(AIMode.SHADOW)
    desk.passed = passed
    with pytest.raises(ModeRefusedError):
        await desk.move(AIMode.LIVE)


@pytest.mark.asyncio
async def test_shadow_costs_money_and_needs_a_budget(desk: Desk) -> None:
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.SHADOW)
    assert refused.value.missing == (Gate.BUDGET,)


@pytest.mark.asyncio
async def test_live_follows_only_on_shadow_of_the_same_reader(desk: Desk) -> None:
    desk.passed = (*passes(*Gate), *passes(*Gate, version="v3"))
    await desk.move(AIMode.RECORDED)
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.LIVE)
    assert refused.value.refusal is ModeRefusal.NOT_FROM_SHADOW
    await desk.move(AIMode.SHADOW)
    with pytest.raises(ModeRefusedError):
        await desk.move(AIMode.LIVE, version="v3")


@pytest.mark.asyncio
async def test_a_new_reader_does_not_inherit_the_mode(desk: Desk) -> None:
    await desk.go_live()
    assert await desk.mode() is AIMode.LIVE
    assert await desk.mode(version="v3") is AIMode.OFF


@pytest.mark.asyncio
async def test_a_gate_that_is_taken_back_ends_live(desk: Desk) -> None:
    await desk.go_live()
    desk.passed = passes(Gate.BUDGET)
    assert await desk.mode() is AIMode.OFF


@pytest.mark.asyncio
async def test_going_down_is_always_possible(desk: Desk) -> None:
    await desk.go_live()
    desk.passed = ()
    for to in (AIMode.SHADOW, AIMode.RECORDED, AIMode.OFF):
        assert (await desk.move(to)).mode is to


@pytest.mark.asyncio
async def test_the_setting_is_a_ceiling(desk: Desk) -> None:
    await desk.go_live()
    for ceiling in AIMode:
        desk.ceiling = ceiling
        assert await desk.mode() is ceiling
    assert lower_of(AIMode.OFF, AIMode.LIVE) is AIMode.OFF
    assert (await AIModes(desk.store).current(SHOP, READER, reader_version=VERSION)).mode is (
        AIMode.OFF
    )


@pytest.mark.asyncio
async def test_a_store_that_cannot_be_read_means_off(desk: Desk) -> None:
    class Broken(ModesInMemory):
        async def get(self, account_id: str, part: AIPart) -> PartMode | None:
            raise ConnectionError("down")

    desk.store = Broken()
    assert await desk.mode() is AIMode.OFF


@pytest.mark.asyncio
async def test_two_people_cannot_move_it_at_once(desk: Desk) -> None:
    await desk.move(AIMode.RECORDED)
    with pytest.raises(ModeConflictError):
        await desk.modes.set_mode(SHOP, READER, AIMode.OFF, reader_version=VERSION,
                                  expected_version=0, by="ravi", reason="x", now=NOW)  # fmt: skip


def test_only_live_answers_count_and_assist_can_only_add_care() -> None:
    assert [mode for mode in AIMode if mode.answers_count] == [AIMode.LIVE]
    assert [mode for mode in AIMode if mode.adds_care] == [AIMode.ASSIST, AIMode.LIVE]
    asking = [AIMode.SHADOW, AIMode.ASSIST, AIMode.LIVE]
    assert [mode for mode in AIMode if mode.asks_a_provider] == asking


# --- Assist: the same gates as live, for the reader of messages only. ----------------------------


@pytest.mark.asyncio
async def test_today_nothing_can_be_switched_to_assist() -> None:
    store = ModesInMemory()
    for stored in AIMode:
        if stored is AIMode.LIVE:
            continue  # Down from live is always possible, and live itself cannot be reached.
        store.modes[SHOP, READER] = PartMode(SHOP, READER, stored, VERSION, version=1)
        desk = Desk(store)
        with pytest.raises(ModeRefusedError) as refused:
            await desk.move(AIMode.ASSIST)
        assert refused.value.refusal is ModeRefusal.GATES_MISSING
        assert refused.value.missing == tuple(Gate)
        # A row that nobody was allowed to write has no effect either.
        assert (await desk.mode()).adds_care is False


@pytest.mark.parametrize("missing", list(Gate))
@pytest.mark.asyncio
async def test_one_missing_gate_is_enough_to_refuse_assist(desk: Desk, missing: Gate) -> None:
    desk.passed = passes(*Gate)
    await desk.move(AIMode.SHADOW)
    desk.passed = passes(*(gate for gate in Gate if gate is not missing))
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.ASSIST)
    assert refused.value.missing == (missing,)


@pytest.mark.asyncio
async def test_assist_follows_only_on_shadow_of_the_same_reader(desk: Desk) -> None:
    desk.passed = (*passes(*Gate), *passes(*Gate, version="v3"))
    await desk.move(AIMode.RECORDED)
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.ASSIST)
    assert refused.value.refusal is ModeRefusal.ASSIST_NOT_FROM_SHADOW
    await desk.move(AIMode.SHADOW)
    with pytest.raises(ModeRefusedError):
        await desk.move(AIMode.ASSIST, version="v3")
    assert (await desk.move(AIMode.ASSIST)).mode is AIMode.ASSIST
    # Live still follows on shadow only, so assist is no way around it.
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.LIVE)
    assert refused.value.refusal is ModeRefusal.NOT_FROM_SHADOW


@pytest.mark.parametrize("part", sorted(set(AIPart) - {READER}))
@pytest.mark.asyncio
async def test_no_other_part_can_assist(desk: Desk, part: AIPart) -> None:
    desk.passed = passes(*Gate, part=part)
    desk.store.modes[SHOP, part] = PartMode(SHOP, part, AIMode.SHADOW, VERSION, version=1)
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.ASSIST, part=part)
    assert refused.value.refusal in {
        ModeRefusal.NO_ASSIST_FOR_THIS_PART,
        ModeRefusal.NOT_STORED_YET,
    }


@pytest.mark.asyncio
async def test_a_gate_that_is_taken_back_ends_assist_at_once(desk: Desk) -> None:
    desk.passed = passes(*Gate)
    await desk.move(AIMode.SHADOW)
    await desk.move(AIMode.ASSIST)
    began = await desk.modes.current(SHOP, READER, reader_version=VERSION)
    may = desk.modes.may_count
    assert await may(SHOP, READER, reader_version=VERSION, began=began)
    desk.passed = passes(Gate.BUDGET)
    assert not (await desk.mode()).adds_care
    assert not await desk.modes.may_count(SHOP, READER, reader_version=VERSION, began=began)


@pytest.mark.parametrize("mode", [AIMode.ASSIST, AIMode.LIVE])
@pytest.mark.asyncio
async def test_an_open_notice_ends_every_mode_with_an_effect(desk: Desk, mode: AIMode) -> None:
    desk.passed = passes(*Gate)
    stored = PartMode(SHOP, READER, mode, VERSION, version=1)
    desk.store.modes[SHOP, READER] = stored
    assert await desk.mode() is mode
    desk.store.modes[SHOP, READER] = replace(stored, open_notice=TOO_MANY_REFUSED)
    assert await desk.mode() is AIMode.OFF


@pytest.mark.asyncio
async def test_refused_answers_send_assist_back_to_shadow_and_a_person_has_to_look(
    desk: Desk,
) -> None:
    desk.passed = passes(*Gate)
    await desk.move(AIMode.SHADOW)
    await desk.move(AIMode.ASSIST)
    results = [await desk.answer(AnswerFate.REFUSED) for _ in range(11)]
    assert results[:10] == [None] * 10
    assert results[10] is not None and results[10].mode is AIMode.SHADOW
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.ASSIST)
    assert refused.value.refusal is ModeRefusal.NOTICE_OPEN


# --- Going back. -------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_too_many_refused_answers_send_it_back_to_shadow_and_tell_a_person(
    desk: Desk,
) -> None:
    await desk.go_live()
    for _ in range(40):
        assert await desk.answer(AnswerFate.USED) is None
    for _ in range(10):
        assert await desk.answer(AnswerFate.REFUSED) is None
    # 10 of 50 is the limit. The eleventh is more.
    back = await desk.answer(AnswerFate.REFUSED)
    assert back is not None
    assert (back.mode, back.changed_by) == (AIMode.SHADOW, "system")
    assert (back.reason, back.open_notice) == (TOO_MANY_REFUSED, TOO_MANY_REFUSED)
    assert await desk.mode() is AIMode.SHADOW


@pytest.mark.asyncio
async def test_a_bad_start_does_not_wait_for_fifty_answers(desk: Desk) -> None:
    await desk.go_live()
    results = [await desk.answer(AnswerFate.REFUSED) for _ in range(11)]
    assert results[:10] == [None] * 10
    assert results[10] is not None


@pytest.mark.asyncio
async def test_old_refusals_leave_the_window(desk: Desk) -> None:
    await desk.go_live()
    for _ in range(10):
        await desk.answer(AnswerFate.REFUSED)
    for _ in range(50):
        await desk.answer(AnswerFate.USED)
    for _ in range(10):
        assert await desk.answer(AnswerFate.REFUSED) is None


@pytest.mark.asyncio
async def test_an_outage_is_not_the_readers_fault(desk: Desk) -> None:
    await desk.go_live()
    for _ in range(60):
        assert await desk.answer(AnswerFate.NO_ANSWER) is None
    assert await desk.mode() is AIMode.LIVE


@pytest.mark.asyncio
async def test_missing_answers_do_not_push_refused_ones_out_of_the_window(desk: Desk) -> None:
    await desk.go_live()
    for _ in range(10):
        await desk.answer(AnswerFate.REFUSED)
    for _ in range(100):
        await desk.answer(AnswerFate.NO_ANSWER)
    assert await desk.answer(AnswerFate.REFUSED) is not None


@pytest.mark.asyncio
async def test_after_going_back_a_person_has_to_look_before_live(desk: Desk) -> None:
    await desk.go_live()
    for _ in range(11):
        await desk.answer(AnswerFate.REFUSED)
    with pytest.raises(ModeRefusedError) as refused:
        await desk.move(AIMode.LIVE)
    assert refused.value.refusal is ModeRefusal.NOTICE_OPEN
    stored = desk.store.modes[SHOP, READER]
    await desk.modes.close_notice(SHOP, READER, expected_version=stored.version, by="asha", now=NOW)
    assert (await desk.move(AIMode.LIVE)).mode is AIMode.LIVE
    # It starts anew: what was refused before does not count against it again.
    assert await desk.answer(AnswerFate.REFUSED) is None


@pytest.mark.asyncio
async def test_the_same_call_is_counted_once(desk: Desk) -> None:
    await desk.go_live()
    for _ in range(20):
        assert await desk.answer(AnswerFate.REFUSED, call_id="one") is None
    assert len(desk.store.answers) == 1


@pytest.mark.asyncio
async def test_an_answer_that_began_in_live_has_no_effect_after_going_back(desk: Desk) -> None:
    began = await desk.go_live()
    may = desk.modes.may_count
    assert await may(SHOP, READER, reader_version=VERSION, began=began)
    for _ in range(11):
        await desk.answer(AnswerFate.REFUSED, began=began)
    assert not await may(SHOP, READER, reader_version=VERSION, began=began)
    # Late answers of those calls do not demote a part that is in shadow already.
    assert await desk.answer(AnswerFate.REFUSED, began=began) is None


@pytest.mark.asyncio
async def test_another_worker_that_was_faster_does_not_break_it(desk: Desk) -> None:
    await desk.go_live()
    for _ in range(10):
        await desk.answer(AnswerFate.REFUSED)

    class Faster(ModesInMemory):
        once = True

        async def save(self, mode: PartMode) -> bool:
            if self.once:
                self.once = False
                stored = self.modes[mode.account_id, mode.part]
                self.modes[mode.account_id, mode.part] = replace(
                    stored, mode=AIMode.OFF, version=stored.version + 1
                )
                return False
            return await super().save(mode)

    faster = Faster()
    faster.modes, faster.answers = desk.store.modes, desk.store.answers
    desk.store = faster
    # A person switched it off in that moment. It stays off and is not moved up to shadow.
    assert await desk.answer(AnswerFate.REFUSED) is None
    assert faster.modes[SHOP, READER].mode is AIMode.OFF


@pytest.mark.parametrize(
    ("failure", "conclusions", "fate"),
    [
        (None, 0, AnswerFate.USED),
        (None, 1, AnswerFate.REFUSED),
        ("invalid_reading", 0, AnswerFate.REFUSED),
        ("malformed_answer", 0, AnswerFate.REFUSED),
        ("limit_reached:lookups", 0, AnswerFate.REFUSED),
        ("reader_failed:TimeoutError", 0, AnswerFate.NO_ANSWER),
        ("provider_quota_exhausted", 0, AnswerFate.NO_ANSWER),
        ("not_redacted", 0, AnswerFate.NO_ANSWER),
    ],
)
def test_what_counts_as_refused(failure: str | None, conclusions: int, fate: AnswerFate) -> None:
    assert fate_of(failure, refused_conclusions=conclusions) is fate


@pytest.mark.asyncio
async def test_no_way_down_from_live_leaves_an_effect(desk: Desk) -> None:
    began = await desk.go_live()
    for _ in range(11):
        await desk.answer(AnswerFate.REFUSED)
    for ceiling in AIMode:
        desk.ceiling = ceiling
        assert not (await desk.mode()).answers_count
    await desk.move(AIMode.RECORDED)
    assert not (await desk.mode()).answers_count
    assert not await desk.modes.may_count(SHOP, READER, reader_version=VERSION, began=began)


@pytest.mark.asyncio
async def test_a_crash_after_the_last_refused_answer_does_not_leave_it_live(desk: Desk) -> None:
    began = await desk.go_live()
    for number in range(11):
        # Stored, and then the worker died before it looked at the rule.
        await desk.store.add_answer(
            AnswerRecord(
                f"call-{number}",
                SHOP,
                READER,
                began.mode,
                began.version,
                AnswerFate.REFUSED,
                None,
                NOW,
            )
        )
    assert await desk.answer(AnswerFate.REFUSED, call_id="call-10") is not None
    assert await desk.mode() is AIMode.SHADOW
