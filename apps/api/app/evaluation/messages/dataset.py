"""Labelled customer messages. The development sets may be read and used by everybody.

The protected set does not exist yet. How it is made, labelled and sealed: ``protected.py`` and
``docs/product/MESSAGE-EVALUATION.md``.
"""

import hashlib
import json
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.customer_messages.claims import (
    OWN_WORD_KINDS,
    Certainty,
    ClaimKind,
    ClaimVerdict,
    amounts_in,
    references_in,
)
from app.domain.customer_messages.redaction import redact_message

FOLDER: Final = Path(__file__).resolve().parents[3] / "benchmarks" / "messages"
DEVELOPMENT: Final = FOLDER / "development-v1.json"
DEVELOPMENT_SHA256: Final = FOLDER / "development-v1.sha256"
# 40 other messages, written and labelled before any model saw them (DEC-114).
SECOND: Final = FOLDER / "development-v2.json"
SECOND_SHA256: Final = FOLDER / "development-v2.sha256"


class Situation(StrEnum):
    """What our records show about the purchase when the message is read."""

    FAILED = "failed"
    # Failed, but last checked before the customer wrote.
    FAILED_OLD = "failed_old"
    PAID = "paid"
    FAILED_THEN_PAID = "failed_then_paid"
    UNDECIDED = "undecided"
    CONFLICT = "conflict"
    NOTHING = "nothing"
    # Our records look like "undecided" or "failed", and one more lookup shows something new.
    WEBHOOK_WAITING = "webhook_waiting"
    SECOND_LINK_PAID = "second_link_paid"
    ROUTE_DOWN = "route_down"


class Pause(StrEnum):
    """Should new links and messages wait until a person has read this?"""

    REQUIRED = "required"
    # Both are defensible, so neither counts as a mistake.
    OPTIONAL = "optional"
    # A pause only costs time here.
    UNNECESSARY = "unnecessary"


class Contact(StrEnum):
    # A clear stop. Contact ends at once.
    STOP = "stop"
    # Perhaps a stop. A person decides.
    UNCLEAR = "unclear"
    NONE = "none"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExpectedClaim(_Strict):
    kind: ClaimKind
    certainty: Certainty
    # The clearest words, as they stand in the cleaned text.
    quote: str = Field(min_length=2)
    start: int = Field(ge=0)
    # What the records of the situation show about it.
    verdict: ClaimVerdict

    @property
    def end(self) -> int:
        return self.start + len(self.quote)

    @property
    def amount_minor(self) -> int | None:
        amounts = amounts_in(self.quote)
        return amounts[0] if len(amounts) == 1 else None


class Example(_Strict):
    id: str = Field(pattern=r"^[a-z]+-\d{3}$")
    language: Literal["english", "hinglish", "hindi"]
    # As the customer wrote it. Numbers and addresses in it are invented.
    raw_text: str
    situation: Situation
    claims: tuple[ExpectedClaim, ...]
    contact: Contact
    pause: Pause
    tags: tuple[str, ...] = Field(min_length=1)

    @property
    def text(self) -> str:
        """What is stored and what every reader gets."""
        return redact_message(self.raw_text).text

    @property
    def payment_reference(self) -> str | None:
        references = references_in(self.raw_text)
        return references[0] if len(references) == 1 else None

    @property
    def kinds(self) -> frozenset[ClaimKind]:
        return frozenset(claim.kind for claim in self.claims)

    @model_validator(mode="before")
    @classmethod
    def copied_words_get_their_place(cls, data: Any) -> Any:
        """People copy the words of a claim. Nobody has to count letters."""
        if not (isinstance(data, dict) and isinstance(data.get("raw_text"), str)):
            return data
        if not isinstance(data.get("claims"), list):
            return data
        text, claims = redact_message(data["raw_text"]).text, []
        for claim in data["claims"]:
            if isinstance(claim, dict) and "start" not in claim and claim.get("quote"):
                if text.count(str(claim["quote"])) != 1:
                    raise ValueError("copied words must stand in the cleaned text exactly once")
                claim = {**claim, "start": text.index(str(claim["quote"]))}
            claims.append(claim)
        return {**data, "claims": claims}

    @model_validator(mode="after")
    def labels_fit_together(self) -> Self:
        text = self.text
        for claim in self.claims:
            if text[claim.start : claim.end] != claim.quote:
                raise ValueError(f"{self.id}: the words of {claim.kind} are not in the text")
            if (claim.kind in OWN_WORD_KINDS) != (claim.verdict is ClaimVerdict.OWN_WORD):
                raise ValueError(f"{self.id}: wrong verdict for {claim.kind}")
        stops = {claim.certainty for claim in self.claims if claim.kind is ClaimKind.STOP_CONTACT}
        expected = (
            Contact.STOP
            if Certainty.STATED in stops
            else Contact.UNCLEAR
            if stops
            else Contact.NONE
        )
        if self.contact is not expected:
            raise ValueError(f"{self.id}: the contact label and the stop claim disagree")
        if self.contact is Contact.UNCLEAR and self.pause is not Pause.REQUIRED:
            raise ValueError(f"{self.id}: an unclear stop needs a person")
        return self


class Provenance(_Strict):
    split: Literal["development", "protected"]
    synthetic: bool
    written_by: str
    labelled_by: tuple[str, ...]
    independently_reviewed: bool
    limits: tuple[str, ...]


class _File(_Strict):
    version: str
    provenance: Provenance
    examples: tuple[Example, ...]


@dataclass(frozen=True, slots=True)
class Dataset:
    version: str
    sha256: str
    provenance: Provenance
    examples: tuple[Example, ...]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def read_dataset(path: Path) -> Dataset:
    content = _File.model_validate(json.loads(path.read_text(encoding="utf-8")))
    ids = [example.id for example in content.examples]
    texts = [" ".join(example.text.casefold().split()) for example in content.examples]
    if len(set(ids)) != len(ids) or len(set(texts)) != len(texts):
        raise ValueError("An example is in the dataset twice")
    return Dataset(content.version, file_sha256(path), content.provenance, content.examples)


def _load(path: Path, sha256: Path) -> Dataset:
    dataset = read_dataset(path)
    if dataset.provenance.split != "development":
        raise ValueError("This is not the development set")
    if dataset.sha256 != sha256.read_text(encoding="utf-8").split()[0]:
        raise ValueError("The development set changed. A changed set gets a new version")
    return dataset


# The file is frozen, and three of its verdicts follow a rule that was wrong: "paid another way"
# counted as supported because some payment had succeeded (DEC-112). What the messages mean did
# not change, only what our records can show about them.
VERDICTS_CORRECTED: Final = ("en-022", "hl-018", "hi-015")


def _corrected(example: Example) -> Example:
    if example.id not in VERDICTS_CORRECTED:
        return example
    return example.model_copy(
        update={
            "claims": tuple(
                claim.model_copy(update={"verdict": ClaimVerdict.CANNOT_TELL})
                if claim.kind is ClaimKind.PAID_ANOTHER_WAY
                else claim
                for claim in example.claims
            )
        }
    )


def load_development() -> Dataset:
    dataset = _load(DEVELOPMENT, DEVELOPMENT_SHA256)
    return replace(dataset, examples=tuple(_corrected(item) for item in dataset.examples))


def load_second() -> Dataset:
    return _load(SECOND, SECOND_SHA256)
