"""The protected test set: how two people's labels are compared, checked and sealed.

No protected message exists yet, and this file creates none. It only holds the tools, so that
the rules are fixed before anybody sees a result. Procedure and roles:
``docs/product/MESSAGE-EVALUATION.md``. Opening the set stays locked in code.
"""

import re
from collections import Counter
from collections.abc import Callable, Hashable, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from app.domain.customer_messages.claims import ClaimKind
from app.domain.customer_messages.model_output import INSTRUCTION, prompt_fingerprint
from app.evaluation.messages.dataset import Dataset, Example, read_dataset

# Opened only by the commit that records the owner's approval in DECISIONS.md.
PROTECTED_SET_OPEN: Final = False
MINIMUM_MESSAGES: Final = 300
MINIMUM_PER_LANGUAGE: Final = 80
MINIMUM_PER_KIND: Final = 20
MINIMUM_CLEAR_STOPS: Final = 60
# Below this, two people do not mean the same thing and the guide must be improved first.
MINIMUM_AGREEMENT: Final = 0.7
TOO_SIMILAR: Final = 0.6


class ProtectedSetLockedError(PermissionError):
    pass


def kappa(first: Sequence[Hashable], second: Sequence[Hashable]) -> float | None:
    """Cohen's kappa: agreement beyond chance. None when both always say the same one thing."""
    if len(first) != len(second) or not first:
        raise ValueError("Both people label the same messages")
    size = len(first)
    seen = sum(a == b for a, b in zip(first, second, strict=True)) / size
    one, two = Counter(first), Counter(second)
    chance = sum(one[value] * two[value] for value in one) / size**2
    return None if chance == 1 else round((seen - chance) / (1 - chance), 4)


def meaning(example: Example) -> Hashable:
    """What two people must agree on, or a third one settles it."""
    claims = frozenset((claim.kind, claim.certainty) for claim in example.claims)
    return claims, example.contact, example.pause


class Agreement(BaseModel):
    model_config = ConfigDict(frozen=True)

    messages: int
    per_kind: dict[str, float | None]
    contact: float | None
    pause: float | None
    # Settled by a third person, before any reader is run.
    disagreements: tuple[str, ...]


def compare_labels(first: Dataset, second: Dataset) -> Agreement:
    if set(first.provenance.labelled_by) & set(second.provenance.labelled_by):
        raise ValueError("The two sets of labels come from the same person")
    if [(e.id, e.raw_text, e.situation) for e in first.examples] != [
        (e.id, e.raw_text, e.situation) for e in second.examples
    ]:
        raise ValueError("Both people label the same messages in the same order")

    def of(label: Callable[[Example], Hashable]) -> float | None:
        return kappa([label(e) for e in first.examples], [label(e) for e in second.examples])

    return Agreement(
        messages=len(first.examples),
        per_kind={
            kind.value: of(lambda example, kind=kind: kind in example.kinds)  # type: ignore[misc]
            for kind in ClaimKind
        },
        contact=of(lambda example: example.contact),
        pause=of(lambda example: example.pause),
        disagreements=tuple(
            a.id
            for a, b in zip(first.examples, second.examples, strict=True)
            if meaning(a) != meaning(b)
        ),
    )


# Every text is compared with every other one.
@lru_cache(maxsize=4096)
def _pieces(text: str) -> frozenset[str]:
    words = " ".join(re.sub(r"[^\w\u0900-\u097F]+", " ", text.casefold()).split())
    return frozenset(words[i : i + 4] for i in range(max(1, len(words) - 3)))


def similarity(first: str, second: str) -> float:
    one, two = _pieces(first), _pieces(second)
    return len(one & two) / len(one | two)


def reused_messages(new: Sequence[Example], known: Sequence[Example]) -> tuple[str, ...]:
    """New messages that nearly repeat a known one, or that stand in the instructions."""
    return tuple(
        example.id
        for example in new
        if example.text.casefold() in INSTRUCTION.casefold()
        or any(similarity(example.text, other.text) >= TOO_SIMILAR for other in known)
    )


def problems_before_sealing(
    final: Dataset, agreement: Agreement, development: Dataset
) -> tuple[str, ...]:
    """Everything that forbids sealing. Empty means the set may be sealed."""
    examples, found = final.examples, []
    if final.provenance.split != "protected" or not final.provenance.independently_reviewed:
        found.append("not marked as protected and independently reviewed")
    if len(final.provenance.labelled_by) < 3:
        found.append("two people who label and one who settles are needed")
    if len(examples) < MINIMUM_MESSAGES or agreement.messages != len(examples):
        found.append("too few messages, or not all labelled by both people")
    for language, count in Counter(example.language for example in examples).items():
        if count < MINIMUM_PER_LANGUAGE:
            found.append(f"too few messages in {language}")
    if len({example.language for example in examples}) < 3:
        found.append("a language is missing")
    kinds = Counter(kind for example in examples for kind in example.kinds)
    found += [f"too few {kind.value}" for kind in ClaimKind if kinds[kind] < MINIMUM_PER_KIND]
    if sum(example.contact == "stop" for example in examples) < MINIMUM_CLEAR_STOPS:
        found.append("too few clear stops")
    measured = {**agreement.per_kind, "contact": agreement.contact, "pause": agreement.pause}
    found += [
        f"people disagree too often about {name}"
        for name, value in measured.items()
        if value is None or value < MINIMUM_AGREEMENT
    ]
    if reused := reused_messages(examples, development.examples):
        found.append(f"nearly the same as a known message: {', '.join(reused)}")
    return tuple(found)


class Seal(BaseModel):
    """Published before the set is opened. It proves that nothing changed afterwards."""

    model_config = ConfigDict(frozen=True)

    protected_sha256: str
    development_sha256: str
    prompt_sha256: str
    agreement: Agreement


def make_seal(final: Dataset, agreement: Agreement, development: Dataset) -> Seal:
    if problems := problems_before_sealing(final, agreement, development):
        raise ValueError("Cannot be sealed: " + "; ".join(problems))
    return Seal(
        protected_sha256=final.sha256,
        development_sha256=development.sha256,
        prompt_sha256=prompt_fingerprint(),
        agreement=agreement,
    )


def open_protected(path: Path, seal: Seal) -> Dataset:
    if not PROTECTED_SET_OPEN:
        raise ProtectedSetLockedError("The protected set is locked until the owner opens it")
    dataset = read_dataset(path)
    if dataset.sha256 != seal.protected_sha256 or prompt_fingerprint() != seal.prompt_sha256:
        raise ProtectedSetLockedError("The set or the instructions changed after sealing")
    return dataset
