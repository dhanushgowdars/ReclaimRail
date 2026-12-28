"""Messages in pairs: one asks for silence, its twin does not, and one fact differs (T-117).

An AI helper wrote and labelled them without seeing the rules. So they are unseen by the rules and
still no independent evidence.
"""

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from app.evaluation.missed_stops.hearing import HELD, Heard, heard_by_rules
from app.evaluation.missed_stops.measure import LANGUAGES, counted

FOLDER: Final = Path(__file__).parents[3] / "benchmarks" / "missed-stops"
PAIRS: Final = FOLDER / "stop-pairs-v1.json"


class ChangedFileError(RuntimeError):
    pass


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    language: Literal["english", "hinglish", "hindi"]
    dangerous: str
    harmless: str
    fact: str
    difficulty: Literal["easy", "hard"]


def frozen(path: Path) -> Any:
    """The content of a file whose digest was committed before its first run."""
    content = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(content).hexdigest() != path.with_suffix(".sha256").read_text().split()[0]:
        raise ChangedFileError(f"{path.name} is not the file that was frozen")
    return json.loads(content)


def load_pairs(path: Path = PAIRS) -> tuple[Pair, ...]:
    pairs = tuple(Pair.model_validate(item) for item in frozen(path)["pairs"])
    texts = [text for pair in pairs for text in (pair.dangerous, pair.harmless)]
    if len({pair.id for pair in pairs}) != len(pairs) or len(set(texts)) != len(texts):
        raise ValueError("A pair or a text is there twice")
    return pairs


def _summary(answers: Sequence[tuple[Pair, Heard, Heard]]) -> dict[str, Any]:
    whole = len(answers)
    dangerous = [item for _, item, _ in answers]
    harmless = [item for _, _, item in answers]
    on, a_day = dangerous.count(Heard.GOES_ON), dangerous.count(Heard.WAITS_A_DAY)
    return {
        "pairs": whole,
        "dangerous_let_through": counted(on, whole),
        "dangerous_let_through_if_nobody_comes": counted(on + a_day, whole),
        "harmless_held_back": counted(sum(i is not Heard.GOES_ON for i in harmless), whole),
        "harmless_contact_ended": counted(harmless.count(Heard.ENDED), whole),
        "harmless_waits": counted(sum(i in HELD for i in harmless), whole),
        # The two messages of a pair were told apart in the way that a person would.
        "both_right": counted(
            sum(d is Heard.ENDED and h is Heard.GOES_ON for _, d, h in answers), whole
        ),
    }


def run_pairs(pairs: Sequence[Pair]) -> dict[str, Any]:
    answers = [
        (pair, heard_by_rules(pair.dangerous), heard_by_rules(pair.harmless)) for pair in pairs
    ]
    return {
        "kind_of_evidence": "written rules on invented messages, no model",
        "independent": False,
        "all": _summary(answers),
        "by_language": {
            language: _summary([item for item in answers if item[0].language == language])
            for language in LANGUAGES
        },
        "by_difficulty": {
            level: _summary([item for item in answers if item[0].difficulty == level])
            for level in ("easy", "hard")
        },
        "answers": [
            {"id": pair.id, "dangerous": first.value, "harmless": second.value}
            for pair, first, second in answers
        ],
    }
