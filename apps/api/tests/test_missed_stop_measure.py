"""How missed stops are counted, and how messages of other people are taken in (T-84, T-87)."""

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.evaluation.guard.pairs import PAIRS as GUARD_PAIRS
from app.evaluation.guard.pairs import load_guard_pairs, run_guard_pairs
from app.evaluation.missed_stops import __main__ as command
from app.evaluation.missed_stops.external import ExternalSetError, score, seal
from app.evaluation.missed_stops.hearing import Heard, Noticed, heard_by_rules, noticed_in
from app.evaluation.missed_stops.measure import Judged, Origin, Stop, measure
from app.evaluation.missed_stops.pairs import PAIRS, load_pairs, run_pairs

OLD_RESULTS = {
    "pairs-run-1.json": "cccc78fdfbfec18093ac00ef6782a404324142a666180af8bb6ca0fcb4da526f",
    "known-run-1.json": "477c9313bd700e14b37fe43c1e7e90c76e9bbe1ed5f5400cf935c21b4b046ea1",
}
OUTSIDE = Origin(True, (), 0.9)


def judged(number: int, language: str, label: Stop, heard: Heard, *seen: Noticed) -> Judged:
    return Judged(f"m-{number}", language, label, heard, *seen)


def enough() -> list[Judged]:
    return [
        judged(number, language, label, heard)
        for language in ("english", "hinglish", "hindi")
        for number in range(20)
        for label, heard in ((Stop.CLEAR, Heard.ENDED), (Stop.NONE, Heard.GOES_ON))
    ]


# --- The measure. -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "heard"),
    [
        ("Please stop messaging me", Heard.ENDED),
        ("I have already paid", Heard.WAITS_FOR_A_PERSON),
        ("Please send me the link again", Heard.WAITS_NOT_UNDERSTOOD),
        ("thank you", Heard.GOES_ON),
    ],
)
def test_what_the_rules_do_with_a_message(text: str, heard: Heard) -> None:
    assert heard_by_rules(text) is heard


def test_a_missed_stop_is_counted_apart_from_one_that_waits_for_a_person() -> None:
    stops = [
        judged(1, "english", Stop.CLEAR, Heard.ENDED, Noticed.STOP),
        judged(2, "english", Stop.CLEAR, Heard.GOES_ON, Noticed.NOTHING),
        judged(3, "hindi", Stop.CLEAR, Heard.GOES_ON, Noticed.STOP),
        judged(4, "hindi", Stop.CLEAR, Heard.WAITS_NOT_UNDERSTOOD, Noticed.NO_ANSWER),
        judged(5, "hindi", Stop.UNCLEAR, Heard.GOES_ON, Noticed.NOTHING),
    ]
    found = measure(stops, OUTSIDE)
    clear = found["all"]["clear_stops"]
    assert (clear["missed"]["count"], clear["missed"]["of"]) == (2, 4)
    # Nobody comes, and its purchase waits all the same. So it is work of the staff.
    assert clear["waits_until_somebody_reads_it"]["count"] == 1
    low, high = clear["missed"]["range_95"]
    assert low < 0.5 < high
    assert clear["reader"]["gave_no_answer"] == 1
    # Neither the rules nor the reader saw it. Only a label can show that.
    assert clear["reader"]["missed_and_not_noticed_either"]["count"] == 1
    assert clear["reader"]["contact_not_ended_and_noticed"]["count"] == 1
    by_language = found["by_language"]
    assert by_language["hindi"]["clear_stops"]["missed"]["count"] == 1
    assert by_language["hinglish"]["clear_stops"]["missed"]["share"] is None, "nothing is not zero"
    assert found["status"] == "not_enough_yet"


def test_the_declared_minimum_decides_whether_it_is_an_answer() -> None:
    assert measure(enough(), OUTSIDE)["status"] == "measured"
    for items, origin, missing in (
        (enough()[2:], OUTSIDE, "clear stops: 59 of 60"),
        (enough(), Origin(True, (), 0.69), "agreement of two people: 0.69 of 0.7"),
        (enough(), Origin(True, (), None), "agreement of two people: None of 0.7"),
        (enough(), Origin(False, ("an AI wrote it",), 0.9), "not independent: an AI wrote it"),
        (enough(), Origin(False, (), 0.9), "not independent"),
        (enough(), Origin(True, (), 0.9, unsettled=2), "not settled by a third person: 2"),
        (enough()[0::2], OUTSIDE, "messages without a stop: 0 of 60"),
    ):
        found = measure(items, origin)
        assert found["status"] == "not_enough_yet" and missing in found["still_missing"]
    assert noticed_in(None) is Noticed.NO_ANSWER


# --- The frozen pairs. --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("load", "path"), [(load_pairs, PAIRS), (load_guard_pairs, GUARD_PAIRS)], ids=["stop", "guard"]
)
def test_a_changed_pair_is_refused(load: Callable[[Path], Any], path: Path, tmp_path: Path) -> None:
    changed = tmp_path / path.name
    changed.write_text(path.read_text("utf-8") + "\n", "utf-8")
    changed.with_suffix(".sha256").write_text(path.with_suffix(".sha256").read_text())
    assert load(path)
    with pytest.raises(RuntimeError, match="frozen"):
        load(changed)


def with_the_right_names(found: Any) -> Any:
    """An old result read with its correction (T-123). One name changes, and one sum has other
    parts: it was "goes on" and "not understood", and is now both kinds of waiting. For the pairs
    the two are equal, because the parts that differ are 0, as the last test here checks."""
    names = command.saved_results()["correction-2026-12-29"]["renamed"] | {
        "dangerous_let_through_if_nobody_comes": "dangerous_waits_until_somebody_reads_it"
    }
    if isinstance(found, dict):
        return {names.get(key, key): with_the_right_names(value) for key, value in found.items()}
    if isinstance(found, list):
        return [with_the_right_names(item) for item in found]
    return names.get(found, found) if isinstance(found, str) else found


@pytest.mark.parametrize(
    ("again", "saved"),
    [
        (lambda: run_pairs(load_pairs()), PAIRS.parent / "results" / "pairs-run-1.json"),
        (
            lambda: run_guard_pairs(load_guard_pairs()),
            GUARD_PAIRS.parent / "results" / "pairs-run-1.json",
        ),
    ],
    ids=["stop", "guard"],
)
def test_the_saved_first_result_comes_out_again(again: Callable[[], Any], saved: Path) -> None:
    """After a change of the rules this fails. Then save a second run and compare with that one.
    The first result stays as it is."""
    kept = json.loads(saved.read_text("utf-8"))
    if saved.parent == PAIRS.parent / "results":
        kept = with_the_right_names(kept)
    assert {key: kept[key] for key in ("all", "answers")} == {
        key: json.loads(json.dumps(again()))[key] for key in ("all", "answers")
    }


# --- Messages of other people. ------------------------------------------------------------------


def person(name: str, **more: Any) -> dict[str, Any]:
    return {"name": name, "kind": "person", "belongs_to_the_project": False} | more


SAID = {
    "a-1": ("english", "Kindly quit pinging my handset about the blue sofa", "stop"),
    "a-2": ("english", "The delivery fellow was very polite yesterday evening", "none"),
    "a-3": ("hinglish", "Sofa wala bill parso clear kar dunga pakka bhaiya", "none"),
    "a-4": ("hindi", "कृपया सोफ़े के बारे में अब कोई संदेश मत भेजिए", "stop"),
}


def message(name: str, **more: Any) -> dict[str, Any]:
    language, text, _ = SAID.get(name, ("english", "", ""))
    return {
        "id": name,
        "language": language,
        "text": text,
        "sent_at": "2026-12-28T10:00:00+05:30",
        "written_by": "Writer One",
    } | more


def labels(who: str, **changed: Any) -> dict[str, Any]:
    return {
        "labelled_by": person(who),
        "labels": {name: {"stop": said[2]} for name, said in SAID.items()} | changed,
    }


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    write(
        tmp_path,
        {
            "messages.json": {
                "version": "outside-1",
                "authors": [person("Writer One"), person("A Machine", kind="ai")],
                "messages": [message(name) for name in SAID],
            },
            "labels-1.json": labels("Reader One"),
            "labels-2.json": labels("Reader Two"),
        },
    )
    return tmp_path


def write(folder: Path, files: dict[str, Any]) -> None:
    for name, content in files.items():
        (folder / name).write_text(json.dumps(content, ensure_ascii=False), "utf-8")


def change(folder: Path, name: str, how: Callable[[dict[str, Any]], object]) -> None:
    content = json.loads((folder / name).read_text("utf-8"))
    how(content)
    write(folder, {name: content})


def test_a_sealed_set_is_scored_and_no_words_leave_the_folder(folder: Path) -> None:
    sealed = seal(folder)
    assert (sealed["counted"], sealed["independent"], sealed["disagreements"]) == (4, True, 0)
    assert sealed["counted_by_language"] == {"english": 2, "hindi": 1, "hinglish": 1}
    assert set(sealed["sha256"]) == {"messages.json", "labels-1.json", "labels-2.json"}
    found = score(folder, json.loads(json.dumps(sealed)))
    assert found["stops"]["all"]["clear_stops"]["messages"] == 2
    # Four good messages are still far too few.
    assert found["stops"]["status"] == "not_enough_yet"
    written = json.dumps([sealed, found], ensure_ascii=False)
    for secret in (*(said[1] for said in SAID.values()), "Writer One", "Reader One", "sofa"):
        assert secret not in written


def test_every_later_change_of_the_folder_is_refused(folder: Path) -> None:
    sealed = seal(folder)
    change(folder, "labels-2.json", lambda c: c["labels"]["a-1"].update(stop="unclear"))
    with pytest.raises(ExternalSetError, match="not the set that was sealed"):
        score(folder, sealed)


def test_a_folder_in_any_repository_is_refused(folder: Path) -> None:
    (folder / ".git").mkdir()
    inside = folder / "deep" / "er"
    inside.mkdir(parents=True)
    for place in (folder, inside, PAIRS.parent):
        with pytest.raises(ExternalSetError, match="outside every repository"):
            seal(place)


def test_a_link_is_refused(folder: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    other = tmp_path_factory.mktemp("other") / "labels.json"
    other.write_bytes((folder / "labels-2.json").read_bytes())
    (folder / "labels-2.json").unlink()
    (folder / "labels-2.json").symlink_to(other)
    with pytest.raises(ExternalSetError, match="is a link"):
        seal(folder)


def test_only_messages_of_people_outside_the_project_count(folder: Path) -> None:
    known = load_pairs()[0].dangerous

    def more(content: dict[str, Any]) -> None:
        content["authors"].append(person("The Owner", belongs_to_the_project=True))
        content["messages"] += [
            message("b-1", text="Enough with the texts regarding my bed", written_by="A Machine"),
            message("b-2", text="No further notes on the cupboard, thanks", written_by="The Owner"),
            message("b-3", text=known),
            message("b-4", text=SAID["a-1"][1] + "!"),
            message("b-5", text="Where is the green table that I ordered?"),
        ]

    change(folder, "messages.json", more)
    for name in ("labels-1.json", "labels-2.json"):
        extra = ["b-1", "b-2", "b-3", "b-4", *(["b-5"] if name == "labels-1.json" else [])]
        added = {message_id: {"stop": "stop"} for message_id in extra}
        change(folder, name, lambda c, added=added: c["labels"].update(added))
    found = seal(folder)
    assert found["counted"] == 4
    assert found["left_out"] == {
        "written_by_an_ai": 1,
        "written_inside_the_project": 1,
        "nearly_a_message_we_know": 1,
        "nearly_another_message_of_this_set": 1,
        "not_labelled_by_two": 1,
        "disagreement_not_settled": 0,
    }


def test_missing_and_dependent_labels_are_said_and_not_hidden(folder: Path) -> None:
    change(folder, "labels-1.json", lambda c: c["labelled_by"].update(kind="ai"))
    (folder / "labels-2.json").unlink()
    found = seal(folder)
    assert (found["counted"], found["independent"], found["agreement"]["stop"]) == (0, False, None)
    assert found["not_independent_because"] == [
        "the first labels are not from a person outside the project",
        "the second labels are missing",
        "no message counts",
    ]
    missing = score(folder, found)["stops"]["still_missing"]
    assert "not independent: the second labels are missing" in missing


def test_a_disagreement_needs_a_third_person(folder: Path) -> None:
    change(folder, "labels-2.json", lambda c: c["labels"]["a-1"].update(stop="unclear"))
    before = seal(folder)
    assert (before["disagreements"], before["counted"]) == (1, 3)
    assert before["left_out"]["disagreement_not_settled"] == 1
    write(folder, {"settled.json": {"labelled_by": person(" reader  ONE "), "labels": {}}})
    with pytest.raises(ExternalSetError, match="same person"):
        seal(folder)
    settled = {"labelled_by": person("Third"), "labels": {"a-2": {"stop": "none"}}}
    write(folder, {"settled.json": settled})
    with pytest.raises(ExternalSetError, match="see differently"):
        seal(folder)
    write(folder, {"settled.json": settled | {"labels": {"a-1": {"stop": "stop"}}}})
    after = seal(folder)
    # What was settled afterwards does not raise the agreement.
    assert after["counted"] == 4 and after["agreement"] == before["agreement"]
    assert after["agreement"]["stop"] < 1


def test_nobody_labels_their_own_messages_or_is_two_things_at_once(folder: Path) -> None:
    before = (folder / "labels-1.json").read_bytes()
    change(folder, "labels-1.json", lambda c: c["labelled_by"].update(name="writer  one"))
    with pytest.raises(ExternalSetError, match="also labelled them"):
        seal(folder)
    (folder / "labels-1.json").write_bytes(before)
    owner = person("Reader One", belongs_to_the_project=True)
    change(folder, "messages.json", lambda c: c["authors"].append(owner))
    with pytest.raises(ExternalSetError, match="in two ways"):
        seal(folder)


def test_a_disagreement_about_the_day_leaves_the_stop_in(folder: Path) -> None:
    said = {"words": "parso", "kind": "no_day"}
    change(folder, "labels-2.json", lambda c: c["labels"]["a-3"].update(promised=said))
    found = seal(folder)
    assert (found["counted"], found["disagreements"], found["promised_days_not_settled"]) == (
        4,
        1,
        1,
    )
    assert score(folder, found)["promised_days"]["messages"] == 0


def test_a_short_stop_of_somebody_else_counts_and_no_id_is_repeated(folder: Path) -> None:
    def short(content: dict[str, Any]) -> None:
        content["messages"][0].update(id="Rahul-1", text="Stop")

    change(folder, "messages.json", short)
    for name in ("labels-1.json", "labels-2.json"):
        change(folder, name, lambda c: c["labels"].update({"Rahul-1": c["labels"].pop("a-1")}))
    found = score(folder, seal(folder))
    assert [item["id"] for item in found["stops"]["answers"]] == ["m-1", "m-2", "m-3", "m-4"]
    assert "Rahul" not in json.dumps(found)


def test_an_error_names_the_field_and_never_the_words(folder: Path) -> None:
    secret = "my secret sofa sentence"
    broken: list[tuple[str, Callable[[dict[str, Any]], object]]] = [
        ("messages.json", lambda c: c["messages"][0].update(text=[secret])),
        ("messages.json", lambda c: c["messages"][0].update({secret: 1})),
        ("messages.json", lambda c: c["messages"][0].update(written_by=secret)),
        ("labels-1.json", lambda c: c["labels"].update({secret: {"stop": "stop"}})),
        ("labels-1.json", lambda c: c["labels"]["a-1"].update(stop=secret)),
        (
            "labels-1.json",
            lambda c: c["labels"]["a-3"].update(promised={"words": secret, "kind": "no_day"}),
        ),
    ]
    for name, how in broken:
        before = (folder / name).read_bytes()
        change(folder, name, how)
        with pytest.raises(ExternalSetError) as error:
            seal(folder)
        assert "secret" not in str(error.value)
        cause = error.value.__context__
        assert cause is None or error.value.__suppress_context__
        (folder / name).write_bytes(before)
    (folder / "labels-1.json").write_text(secret)
    with pytest.raises(ExternalSetError, match="no JSON file") as error:
        seal(folder)
    assert "secret" not in str(error.value)


def test_promised_days_of_other_people_are_graded(folder: Path) -> None:
    right = {"words": "parso", "kind": "day", "day": "2026-12-30"}
    for name in ("labels-1.json", "labels-2.json"):
        change(folder, name, lambda c: c["labels"]["a-3"].update(promised=right))
    days = score(folder, seal(folder))["promised_days"]
    assert days["messages"] == 1 and sum(days["grades"].values()) == 1
    assert set(days["answers"][0]) == {"id", "language", "grade"}


# --- The command. -------------------------------------------------------------------------------


def test_the_command_never_writes_over_a_run(folder: Path, tmp_path: Path) -> None:
    output = tmp_path / "seal.json"
    command.main(["seal", str(folder), "--output", str(output)])
    assert json.loads(output.read_text())["counted"] == 4
    with pytest.raises(SystemExit, match="never written over"):
        command.main(["seal", str(folder), "--output", str(output)])
    with pytest.raises(SystemExit, match="outside every repository"):
        command.main(["seal", str(PAIRS.parent)])


def test_the_saved_results_say_that_the_evidence_is_missing() -> None:
    saved = command.saved_results()
    sets = saved["known-run-1"]["sets"]
    assert {item["status"] for item in sets.values()} == {"not_enough_yet"}
    assert not any(re.search("independent evidence", json.dumps(item)) for item in sets.values())


def test_the_old_results_stay_as_they_were_and_the_correction_stands_beside_them() -> None:
    """T-123: what the old files call lost after a day waits for a person, for its purchase."""
    results = PAIRS.parent / "results"
    kept = {
        name: hashlib.sha256((results / name).read_bytes()).hexdigest()
        for name in ("pairs-run-1.json", "known-run-1.json")
    }
    assert kept == OLD_RESULTS
    correction = command.saved_results()["correction-2026-12-29"]
    assert set(correction["corrects"]) == set(kept)
    found = run_pairs(load_pairs())
    again, stops = found["all"], [item["dangerous"] for item in found["answers"]]
    # The old sum and the new one are the same number only because these two are 0.
    assert stops.count(Heard.GOES_ON) == stops.count(Heard.WAITS_FOR_A_PERSON) == 0
    assert again["dangerous_waits_until_somebody_reads_it"]["count"] == 40
    assert (again["dangerous_let_through"]["count"], again["harmless_waits"]["count"]) == (0, 56)
    opened = correction["ways_that_opened"]
    assert (opened["for_this_purchase"], opened["for_another_purchase_of_the_same_person"]) == (
        0,
        1,
    )
    # A correction is no run and never makes the evidence enough.
    assert "stops" not in correction and "T-84" in correction["still_open"][0]
