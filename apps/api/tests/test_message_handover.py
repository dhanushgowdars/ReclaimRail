"""The way of the protected messages: handed over, checked, sealed, locked, read.

EVERY MESSAGE, LABEL AND PERSON HERE IS INVENTED BY THE AI HELPER, only to test the way. They are
no protected messages and no evidence about any reader. No model is asked.
"""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from app.domain.customer_messages import model_output
from app.evaluation.messages import compare, handover, live, protected
from app.evaluation.messages.compare_plan import DRAFT, ComparisonPlan, estimate, sent_text
from app.evaluation.messages.compare_run import play, report, seal_sha256
from app.evaluation.messages.dataset import load_development
from app.evaluation.messages.invented_providers import invented_provider
from app.evaluation.messages.live import LiveCallsLockedError
from app.evaluation.messages.protected import ProtectedSetLockedError
from app.evaluation.missed_stops.external import ExternalSetError

FREE = {"x-ratelimit-limit-requests": "100", "x-ratelimit-limit-tokens": "8000"}
GROQ, GEMINI = "groq:openai/gpt-oss-120b", "gemini:gemini-3.6-flash"
KEYS = {"groq": SecretStr("k"), "gemini": SecretStr("k")}
Files = dict[str, Any]


def claim(kind: str, quote: str, verdict: str = "own_word") -> dict[str, str]:
    """Without a place: people copy words and count no letters."""
    return {"kind": kind, "certainty": "stated", "quote": quote, "verdict": verdict}


def message(
    number: int, language: str, text: str, contact: str, pause: str, *claims: dict[str, str]
) -> dict[str, Any]:
    return {
        # As if somebody had put a name into the ID.
        "id": f"asha-{number:03d}",
        "language": language,
        "raw_text": text,
        "situation": "failed",
        "claims": list(claims),
        "contact": contact,
        "pause": pause,
        "tags": ["invented_for_a_test"],
    }


INVENTED = [
    message(
        1,
        "english",
        "Teapot money vanished from my wallet, I demand a refund, and quit pinging me",
        "stop",
        "required",
        claim("money_debited", "money vanished from my wallet", "cannot_tell"),
        claim("dispute", "I demand a refund"),
        claim("stop_contact", "quit pinging me"),
    ),
    message(
        2,
        "hinglish",
        "ketli ka transaction adhoora reh gaya, somvar tak bhar dunga",
        "none",
        "unnecessary",
        claim("payment_not_made", "transaction adhoora reh gaya", "supported"),
        claim("promise_to_pay", "somvar tak bhar dunga"),
    ),
    message(
        3,
        "hindi",
        "केतली के लिए बैंक ने एक रुपया तक नहीं लिया",
        "none",
        "optional",
        claim("money_not_debited", "एक रुपया तक नहीं लिया", "cannot_tell"),
    ),
    message(
        4,
        "english",
        "My cousin settled the kettle in coins at your counter",
        "none",
        "required",
        claim("paid_another_way", "settled the kettle in coins", "cannot_tell"),
    ),
    message(
        5,
        "english",
        "That porcelain jug is fully paid for",
        "none",
        "required",
        claim("payment_made", "fully paid for", "not_supported"),
    ),
]


def who(name: str, **changes: object) -> dict[str, object]:
    return {"name": name, "kind": "person", "belongs_to_the_project": False} | changes


def labelled(*names: str) -> dict[str, Any]:
    return {
        "version": "invented-1",
        "provenance": {
            "split": "protected",
            "synthetic": True,
            "written_by": "Wanda and Walter",
            "labelled_by": list(names),
            "independently_reviewed": len(names) == 3,
            "limits": [],
        },
        "examples": json.loads(json.dumps(INVENTED)),
    }


def files() -> Files:
    return {
        "people.json": {
            "writers": [who("Wanda"), who("Walter")],
            "labelled": [who("Lara"), who("Leo")],
            "settled": who("Sven"),
        },
        "labels-1.json": labelled("Lara"),
        "labels-2.json": labelled("Leo"),
        "final.json": labelled("Lara", "Leo", "Sven"),
    }


def save(folder: Path, content: Files) -> Path:
    folder.mkdir(exist_ok=True)
    for name, item in content.items():
        (folder / name).write_text(json.dumps(item, ensure_ascii=False), "utf-8")
    return folder


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch) -> None:
    """Five messages can never be a protected set. Only these tests lower the smallest numbers."""
    for name, number in (("MESSAGES", 5), ("PER_LANGUAGE", 1), ("PER_KIND", 1), ("CLEAR_STOPS", 1)):
        monkeypatch.setattr(protected, f"MINIMUM_{name}", number)


def test_a_complete_set_is_sealed_and_nothing_private_is_printed(
    small: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, output = save(tmp_path / "theirs", files()), tmp_path / "seal.json"
    assert handover.main(["check", str(folder)]) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["problems"] == [] and found["may_be_sealed"] is True
    assert (found["messages"], found["clear_stops"]) == (5, 1)
    assert found["declared_as_invented"] is True
    assert found["by_language"] == {"english": 3, "hindi": 1, "hinglish": 1}
    assert found["agreement"]["contact"] == 1.0 and found["agreement"]["disagreements"] == 0

    assert handover.main(["seal", str(folder), "--output", str(output)]) == 0
    printed = json.dumps(found) + capsys.readouterr().out + output.read_text("utf-8")
    assert not [word for word in ("asha", "Teapot", "Wanda", "Lara") if word in printed]
    with pytest.raises(SystemExit, match="exists already"):
        handover.main(["seal", str(folder), "--output", str(output)])


def test_the_real_minimum_refuses_a_small_set(tmp_path: Path) -> None:
    folder = save(tmp_path / "theirs", files())
    found = handover.check(folder)
    assert found["may_be_sealed"] is False
    assert {"too few messages, or not all labelled by both people", "too few clear stops"} <= {
        *found["problems"]
    }
    with pytest.raises(ExternalSetError, match="Cannot be sealed"):
        handover.seal(folder)


def an_ai_wrote(content: Files) -> None:
    content["people.json"]["writers"][0]["kind"] = "ai"


def the_project_settled(content: Files) -> None:
    content["people.json"]["settled"]["belongs_to_the_project"] = True


def one_writer(content: Files) -> None:
    content["people.json"]["writers"].pop()


def a_writer_settled(content: Files) -> None:
    content["people.json"]["settled"] = who("Wanda")
    content["final.json"]["provenance"]["labelled_by"][2] = "Wanda"


def somebody_else_labelled(content: Files) -> None:
    content["labels-1.json"]["provenance"]["labelled_by"] = ["Somebody"]


def a_label_was_changed_afterwards(content: Files) -> None:
    content["final.json"]["examples"][1]["pause"] = "required"


def a_verdict_was_changed_afterwards(content: Files) -> None:
    content["final.json"]["examples"][4]["claims"][0]["verdict"] = "supported"


def other_words_say_who_wrote(content: Files) -> None:
    content["final.json"]["provenance"]["written_by"] = "Generated with a model for the project"


def a_message_was_changed_afterwards(content: Files) -> None:
    content["final.json"]["examples"][4]["raw_text"] += " since May"


def a_known_message(content: Files) -> None:
    known = load_development().examples[0]
    for name in ("labels-1.json", "labels-2.json", "final.json"):
        content[name]["examples"][3]["raw_text"] = known.raw_text
        content[name]["examples"][3]["claims"] = []


def the_same_twice(content: Files) -> None:
    for name in ("labels-1.json", "labels-2.json", "final.json"):
        content[name]["examples"].append(
            INVENTED[4] | {"id": "asha-006", "raw_text": "That porcelain jug is fully paid for!!"}
        )


@pytest.mark.parametrize(
    ("spoil", "problem"),
    [
        (an_ai_wrote, "is an AI or belongs to the project"),
        (the_project_settled, "is an AI or belongs to the project"),
        (one_writer, "fewer than two people wrote"),
        (a_writer_settled, "wrote messages also labelled"),
        (somebody_else_labelled, "name other people"),
        (a_label_was_changed_afterwards, "changed although both people agreed: m-002"),
        (a_verdict_was_changed_afterwards, "changed although both people agreed: m-005"),
        (other_words_say_who_wrote, "names other writers"),
        (a_message_was_changed_afterwards, "holds other messages"),
        (a_known_message, "1 nearly the same as a message we know"),
        (the_same_twice, "1 nearly the same as another one of this set"),
    ],
)
def test_what_is_no_independent_evidence_is_never_sealed(
    small: None, tmp_path: Path, spoil: Callable[[Files], None], problem: str
) -> None:
    content = files()
    spoil(content)
    folder = save(tmp_path / "theirs", content)
    assert any(problem in item for item in handover.check(folder)["problems"])
    with pytest.raises(ExternalSetError, match="Cannot be sealed"):
        handover.seal(folder)


def test_only_a_difference_may_be_settled(small: None, tmp_path: Path) -> None:
    content = files()
    content["labels-2.json"]["examples"][2]["pause"] = "unnecessary"
    content["final.json"]["examples"][2]["pause"] = "unnecessary"
    found = handover.check(save(tmp_path / "theirs", content))
    assert found["agreement"]["disagreements"] == 1
    assert not any("changed" in item for item in found["problems"])


def test_an_error_names_the_place_and_never_the_words(tmp_path: Path) -> None:
    content = files()
    first = content["final.json"]["examples"][0]
    first["claims"][0]["quote"] = "secret words nobody wrote"
    content["final.json"]["examples"][1]["note of Asha"] = "private"
    folder = save(tmp_path / "theirs", content)
    with pytest.raises(ExternalSetError) as error:
        handover.check(folder)
    said = str(error.value)
    assert "examples.0: copied words must stand" in said and "examples.1.*: extra" in said
    assert "secret" not in said and "Asha" not in said and "private" not in said
    # Words that stand there twice have no place of their own.
    first["claims"][0]["quote"] = "an"
    with pytest.raises(ExternalSetError, match="exactly once"):
        handover.check(save(folder, content))
    (folder / "people.json").unlink()
    with pytest.raises(ExternalSetError, match=r"people\.json is missing"):
        handover.check(folder)


def test_a_folder_in_a_repository_is_refused() -> None:
    with pytest.raises(ExternalSetError, match="outside every repository"):
        handover.check(Path(__file__).parent)


# --- After the seal. -----------------------------------------------------------------------------


def plan(sealed: dict[str, Any], **changes: Any) -> ComparisonPlan:
    """As if the owner had read and confirmed every price and limit."""
    draft = json.loads(DRAFT.read_text("utf-8"))
    groq, gemini = draft["candidates"]
    gemini["limits"] = dict(groq["limits"])
    for number in (groq["limits"], groq["price"], gemini["limits"], gemini["price"]):
        number["confirmed_by_owner"] = True
    ours = {"dataset": "protected", "seal_sha256": seal_sha256(sealed)}
    return ComparisonPlan.model_validate(draft | ours | changes)


def answers(right: bool, asked: list[str]) -> Callable[[str], str]:
    def answer(text: str) -> str:
        asked.append(text)
        (labels,) = (m["claims"] for m in INVENTED if sent_text(m["raw_text"]) == text)
        claims = [{k: c[k] for k in ("kind", "certainty", "quote")} for c in labels]
        return json.dumps(
            {
                "understood": "all",
                "languages": ["en"],
                "claims": claims if right else [],
                "unread": [],
            }
        )

    return answer


def places(asked: list[str]) -> dict[str, httpx2.AsyncBaseTransport]:
    return {
        GROQ: invented_provider("groq", answers(True, asked), limits=FREE),
        GEMINI: invented_provider("gemini", answers(False, asked)),
    }


@pytest.mark.asyncio
async def test_two_locks_hold_and_each_one_alone_is_enough(
    small: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    theirs = save(tmp_path / "theirs", files())
    sealed, asked = handover.seal(theirs), list[str]()
    ours, run = plan(sealed, decision="DEC-999"), tmp_path / "run"
    others: dict[str, Any] = {"external": theirs, "sealed": sealed}
    # Closed: not even invented answers may meet these messages.
    with pytest.raises(ProtectedSetLockedError):
        await play(ours, run, KEYS, **others, instead=places(asked))
    # An approved plan alone does not open the set.
    monkeypatch.setattr(live, "APPROVED_PLAN", ours.fingerprint())
    with pytest.raises(ProtectedSetLockedError):
        await play(ours, run, KEYS, **others)
    # An open set alone approves no plan. This is the command of a real run.
    monkeypatch.setattr(live, "APPROVED_PLAN", None)
    monkeypatch.setattr(protected, "PROTECTED_SET_OPEN", True)
    for name, content in (("plan", ours.model_dump(mode="json")), ("seal", sealed)):
        (tmp_path / f"{name}.json").write_text(json.dumps(content), "utf-8")
    command = ["run", str(tmp_path / "plan.json"), str(run)]
    with pytest.raises(LiveCallsLockedError):
        compare.main([*command, "--external", str(theirs), "--seal", str(tmp_path / "seal.json")])
    # And without an approval the messages are not even looked for.
    with pytest.raises(LiveCallsLockedError):
        await play(ours, run, KEYS, external=tmp_path / "nowhere", sealed=sealed)
    assert asked == [] and not run.exists()


def test_after_the_owner_opened_it_every_candidate_gets_all_scores(
    small: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    theirs = save(tmp_path / "theirs", files())
    sealed, asked, run = handover.seal(theirs), list[str](), tmp_path / "run"
    monkeypatch.setattr(protected, "PROTECTED_SET_OPEN", True)

    def go(one: ComparisonPlan, folder: Path = run) -> str:
        return asyncio.run(
            play(
                one,
                folder,
                KEYS,
                external=theirs,
                sealed=sealed,
                instead=places(asked),
                sleep=lambda seconds: None,
            )
        )

    ours = plan(sealed)
    # The second time nothing is asked again.
    assert go(ours) == go(ours) == "finished" and len(asked) == 10
    with monkeypatch.context() as other:
        other.setattr(model_output, "INSTRUCTION", model_output.INSTRUCTION + " Be brief.")
        with pytest.raises(ProtectedSetLockedError, match="instructions changed"):
            go(ours)
    for name, content in (("plan", ours.model_dump(mode="json")), ("seal", sealed)):
        (tmp_path / f"{name}.json").write_text(json.dumps(content), "utf-8")
    seal_file = str(tmp_path / "seal.json")
    given = [str(tmp_path / "plan.json"), str(run), "--external", str(theirs), "--seal", seal_file]
    assert compare.main(["report", *given]) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["origin_of_the_messages"] == {
        "split": "protected",
        "invented": True,
        "labelled_by_people_outside_the_project": True,
        "origin_is_declared_only": True,
    }
    right, silent = (found["side_by_side"][name] for name in (GROQ, GEMINI))
    assert (right["exactly_right"]["count"], silent["exactly_right"]["count"]) == (5, 0)
    assert right["missed_stops"]["reader_alone"]["count"] == 0
    assert silent["missed_stops"]["reader_alone"]["examples"] == ["m-001"]
    assert set(right["exactly_right_by_language"]) == {"english", "hindi", "hinglish"}
    # Invented answers stay invented, whatever the messages are.
    assert right["says_something_about_ai_quality"] is False
    assert not [word for word in ("asha", "Teapot", "Wanda") if word in json.dumps(found)]

    with pytest.raises(ExternalSetError, match="another seal"):
        go(plan(sealed, seal_sha256="0" * 64), tmp_path / "other")
    with pytest.raises(ExternalSetError, match="outside"):
        go(ours, Path(__file__).parent / "never-written")
    final = theirs / "final.json"
    final.write_text(final.read_text("utf-8").replace("supported", "cannot_tell", 1), "utf-8")
    with pytest.raises(ProtectedSetLockedError, match="changed"):
        go(ours, tmp_path / "other")
    final.write_text(final.read_text("utf-8").replace("Teapot", "Pot"), "utf-8")
    monkeypatch.setattr(protected, "PROTECTED_SET_OPEN", False)
    with pytest.raises(ProtectedSetLockedError, match="locked"):
        asyncio.run(report(ours, run, external=theirs, sealed=sealed))
    assert len(asked) == 10 and not (tmp_path / "other").exists()


@pytest.mark.asyncio
async def test_a_known_set_never_looks_independent(tmp_path: Path) -> None:
    draft = ComparisonPlan.model_validate_json(DRAFT.read_text("utf-8"))
    empty = {
        name: invented_provider(
            name.split(":")[0],
            lambda text: '{"understood":"nothing","languages":[],"claims":[],"unread":[]}',
            limits=FREE,
        )
        for name in (GROQ, GEMINI)
    }
    await play(draft, tmp_path, KEYS, instead=empty, sleep=lambda seconds: None)
    origin = (await report(draft, tmp_path))["origin_of_the_messages"]
    assert origin["split"] == "development" and origin["invented"] is True
    assert origin["labelled_by_people_outside_the_project"] is False
    assert estimate(draft)["sets"]["300 protected messages"]["candidates"][GROQ]["requests"] == 300
