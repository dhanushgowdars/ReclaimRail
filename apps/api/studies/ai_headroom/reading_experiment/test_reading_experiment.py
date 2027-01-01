"""The experiment before it exists: fixed cards, checked tables, equal arms and a closed lock."""

import asyncio
import csv
import json
import shutil
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.evaluation.messages import live
from app.evaluation.messages.compare_plan import is_approved, load_plan, missing_before_a_run
from app.evaluation.missed_stops.external import ExternalSetError
from studies.ai_headroom.reading_experiment import __main__ as command
from studies.ai_headroom.reading_experiment import people
from studies.ai_headroom.reading_experiment.arms import Arm, decide, way_named
from studies.ai_headroom.reading_experiment.cards import (
    LANGUAGES,
    RECIPE,
    SITUATIONS,
    Card,
    make_cards,
)
from studies.ai_headroom.reading_experiment.people import Case, HumanReading, Judgement, Says, Step
from studies.ai_headroom.reading_experiment.rehearsal import invented_people, rehearse
from studies.ai_headroom.reading_experiment.run import report_before
from studies.ai_headroom.reading_experiment.score import numbers, right_payment

HERE = Path(__file__).parent
CARDS = make_cards()


@pytest.fixture(scope="module")
def finished(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("people")
    invented_people(folder)
    return folder


@pytest.fixture
def folder(finished: Path, tmp_path: Path) -> Path:
    shutil.copytree(finished, tmp_path / "people")
    return tmp_path / "people"


def change(path: Path, edit: Callable[[list[dict[str, str]]], None]) -> None:
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    columns = list(rows[0])
    edit(rows)
    path.unlink()
    people.save_table(path, columns, rows)


def card_with(situation: str, wish: str) -> Card:
    return next(card for card in CARDS if (card.situation, card.wish) == (situation, wish))


def case(card: Card, text: str, *says: Says, **more: Any) -> Case:
    said = HumanReading(says, more.get("sure", True), more.get("amount_minor"), more.get("way"))
    return Case("x-1", card, text, 1, (said, said), Judgement("none", Step.PERSON))


# --- The cards. ---------------------------------------------------------------------------------


def test_the_cards_are_fixed_and_balanced() -> None:
    assert make_cards() == CARDS and len(CARDS) == 132
    assert set(Counter(card.language for card in CARDS).values()) == {44}
    for language in LANGUAGES:
        mine = Counter((card.situation, card.wish) for card in CARDS if card.language == language)
        assert mine == Counter({(situation, wish): count for situation, wish, count in RECIPE})


def test_a_card_never_shows_what_the_customer_could_not_know() -> None:
    for card in CARDS:
        later = SITUATIONS[card.situation].later
        told = sum(f"{letter}: " in card.story for letter in card.letters)
        assert told == len(card.facts.payments) - later
        assert all(f"{letter}: " in card.records for letter in card.letters)
        assert "pay_" not in card.story + card.records
        if card.situation == "only_the_time_differs":
            first, second = card.facts.payments
            assert first.created_at != second.created_at
            assert (first.amount_minor, first.method) == (second.amount_minor, second.method)


# --- The tables. --------------------------------------------------------------------------------


def test_the_invented_set_is_large_enough_and_holds_no_words_or_names(finished: Path) -> None:
    sealed = people.seal_all(finished)
    assert people.not_enough(sealed) == []
    assert sealed["counted"] == 132
    printed = json.dumps(sealed)
    texts = [item.text for item in people.collect(finished).cases]
    assert not any(text in printed for text in texts) and "Writer" not in printed


def test_a_smaller_set_is_named_as_too_small(finished: Path) -> None:
    sealed = people.seal_all(finished)
    less = {
        **sealed,
        "counted": 119,
        "by_right_step": {"person": 60},
        "writers": 3,
        "agreement": {"payment": 0.69, "step": None},
    }
    assert people.not_enough(less) == [
        "fewer than 120 messages count",
        "fewer than 4 writers",
        "the two people agree too little (0.7)",
    ]


def test_nobody_sees_the_payments_before_both_have_read_the_words(folder: Path) -> None:
    (folder / "to-decide.csv").unlink()
    (folder / "reader-2.csv").unlink()
    with pytest.raises(ExternalSetError, match=r"reader-2\.csv"):
        people.write_payments(folder)
    assert not (folder / "to-decide.csv").exists()


def _first(**cells: str) -> Callable[[list[dict[str, str]]], None]:
    return lambda rows: rows[0].update(cells)


@pytest.mark.parametrize(
    ("name", "edit", "why"),
    [
        ("reader-1.csv", _first(says="maybe"), "unknown word"),
        ("reader-1.csv", _first(says=""), "unknown word"),
        ("reader-1.csv", _first(says="nothing stop"), "unknown word"),
        ("reader-1.csv", _first(amount="12.50"), "unknown word"),
        ("reader-1.csv", _first(way="cash"), "unknown word"),
        ("reader-1.csv", _first(message="other words"), "was changed"),
        ("reader-1.csv", lambda rows: rows.pop(), "every message"),
        ("decided-reader-1.csv", _first(payment="Z"), "unknown answer"),
        ("decided-reader-1.csv", _first(step="call"), "unknown answer"),
        ("decided-third.csv", lambda rows: rows.append(dict(rows[0])), "twice"),
    ],
)
def test_a_wrong_table_is_refused_without_its_words(
    folder: Path, name: str, edit: Callable[[list[dict[str, str]]], None], why: str
) -> None:
    (folder / "to-decide.csv").unlink()
    change(folder / name, edit)
    with pytest.raises(ExternalSetError, match=why) as wrong:
        people.write_payments(folder)
        people.write_decisions(folder)
    assert "other words" not in str(wrong.value) and "maybe" not in str(wrong.value)


def test_a_changed_set_does_not_fit_its_seal(folder: Path) -> None:
    sealed = people.seal_all(folder)
    change(folder / "reader-1.csv", _first(says="unclear"))
    with pytest.raises(ExternalSetError, match="sealed"):
        report_before(folder, sealed)


def test_a_changed_card_and_a_folder_in_the_repository_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ExternalSetError, match="outside"):
        people.write_cards(HERE)
    people.write_cards(tmp_path)
    change(tmp_path / "cards-hindi.csv", _first(story="Another story", message="words"))
    people.save_table(
        tmp_path / "people.csv",
        people.PEOPLE,
        [
            {
                "role": "writer",
                "name": "W",
                "file": "cards-hindi.csv",
                "belongs_to_the_project": "no",
            }
        ],
    )
    with pytest.raises(ExternalSetError, match="card was changed"):
        people.write_messages(tmp_path)


# --- The arms. ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "way"),
    [
        ("paid by GPay", "upi"),
        ("credit card se kiya", "card"),
        ("यूपीआई से किया", "upi"),
        ("net banking", "netbanking"),
        ("UPI failed, then card", None),
        ("I discarded it", None),
        ("nothing named", None),
    ],
)
def test_one_way_of_paying_is_named_or_none(words: str, way: str | None) -> None:
    assert way_named(words) == way


def saved(text: str, *kinds: str, **more: Any) -> dict[str, Any]:
    """A line of ``compare run`` about the whole message."""
    claim = {
        "certainty": "stated",
        "start": 0,
        "end": len(text),
        "amount_minor": more.get("amount_minor"),
        "payment_reference": None,
    }
    return {"complete": True, "claims": [{"kind": kind, **claim} for kind in kinds]}


def test_the_same_understanding_gives_the_same_answer_whoever_read_it() -> None:
    """Otherwise a difference between the arms would be one of our code and not of the reader."""
    seen = set()
    for card in CARDS:
        meant = SITUATIONS[card.situation].meant
        payment = card.facts.payments[meant or 0]
        text = f"{payment.amount_minor // 100} rupees by {payment.method}"
        for says, kind in people.KIND_OF.items():
            amount = None if says is Says.STOP else payment.amount_minor
            one = case(card, text, says, amount_minor=payment.amount_minor, way=payment.method)
            by_person = decide(one, Arm.PERSON_1).answer
            by_model = decide(one, Arm.AI, saved(text, kind.value, amount_minor=amount)).answer
            assert by_person == by_model, (card.id, says)
            seen.add(by_person)
    assert len(seen) >= 8


def test_a_link_only_adds_a_person() -> None:
    """Money that went back, or that the shop has twice, needs one. Nothing needs one less."""
    for situation, wish, before, after in (
        ("returned", "paid_clear", Step.NOTHING, Step.PERSON),
        ("paid_twice", "paid_open", Step.NOTHING, Step.PERSON),
        ("paid", "has_paid", Step.NOTHING, Step.NOTHING),
        ("one_open", "paid_clear", Step.PERSON, Step.PERSON),
    ):
        one = case(card_with(situation, wish), "I already paid")
        assert decide(one, Arm.TODAY).answer.step is before
        assert decide(one, Arm.LINKED).answer.step is after


def test_beside_the_rules_a_model_never_takes_care_away() -> None:
    """Every card, sentences that the rules read and some they do not, and a silent model."""
    care = {Step.STOP: 2, Step.PERSON: 1}
    for card in CARDS:
        for text in ("Please stop messaging me", "I already paid", "zig zag zog", "ok thanks"):
            one = case(card, text)
            rules = care.get(decide(one, Arm.LINKED).answer.step, 0)
            for reading in (None, saved(text), saved(text, "payment_not_made")):
                beside = care.get(decide(one, Arm.AI_BESIDE_RULES, reading).answer.step, 0)
                assert beside >= rules, (card.id, text)


def test_without_an_answer_of_the_model_the_rules_decide() -> None:
    one = case(CARDS[0], "I already paid")
    silent = decide(one, Arm.AI, None)
    assert silent.answer == decide(one, Arm.LINKED).answer and not silent.answered


# --- The whole way, and the lock. ---------------------------------------------------------------


def test_the_rehearsal_goes_from_cards_to_gates(tmp_path: Path) -> None:
    found = asyncio.run(rehearse(tmp_path))
    before, after = found["before_a_model"], found["with_a_model"]
    assert found["ended"] == "finished" and before["a_model_may_be_proposed"]
    assert set(before["arms"]) == {arm.value for arm in Arm if "ai" not in arm.value.split("_")}
    # The same invented understanding in both arms, so nothing may differ.
    assert after["arms"][Arm.AI.value] == after["arms"][Arm.PERSON_1.value]
    assert after["minutes_of_a_person"]["saved_share"] == 0.5
    assert after["passed"] and all(after["gates"].values())
    # Two payments that only the time tells apart: our form cannot hold it, and that is shown.
    assert before["people_wrong_although_a_payment_is_meant"] == 6


def test_a_missed_gate_is_not_passed(finished: Path) -> None:
    """Not measured counts as not passed: here no model and no clock."""
    cases = people.collect(finished).cases
    wrong = [decide(item, Arm.TODAY) for item in cases]
    counts = numbers(cases, wrong)
    assert counts["right_payment"]["count"] == sum(
        right_payment(mine.answer, item.right) for mine, item in zip(wrong, cases, strict=True)
    )
    assert counts["right_payment"]["count"] < len(cases)


def test_the_draft_of_the_run_is_locked() -> None:
    plan = load_plan(HERE / "draft-plan.json")
    assert live.APPROVED_PLAN is None and plan.decision is None and not is_approved(plan)
    assert plan.seal_sha256 == "0" * 64, "no messages exist, so nothing can be sealed"
    assert "the number of the owner's decision" in missing_before_a_run(plan)


def test_the_commands_print_counts_and_no_trace(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    command.main(["cards", str(tmp_path)])
    assert json.loads(capsys.readouterr().out) == {"english": 44, "hindi": 44, "hinglish": 44}
    with pytest.raises(SystemExit, match="exists already"):
        command.main(["cards", str(tmp_path)])
