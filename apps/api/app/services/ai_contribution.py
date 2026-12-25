"""What models contributed to one case, as part of the decision receipt.

Three questions, answered by code: what came from a model, what did our code confirm by itself,
and did any of that add something the rules did not have. "Meaningful" is meant strictly: it was
confirmed or asks for more care, and the rules had not said it. An answer that only repeats the
rules counts as confirmed and not as meaningful. Whether good wording helps a person is a question
for people, not for this record.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from app.domain.purchase_investigation.connections import EvidenceConnection

CONTRIBUTION_VERSION: Final = "ai-contribution-v1"
# Code compared the claim with payment records and reached a verdict, for or against it.
CHECKED_VERDICTS: Final = frozenset({"supported", "not_supported", "conflicting"})


@dataclass(frozen=True, slots=True)
class ReadClaim:
    says: str
    confirmed: bool
    reasons: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "says": self.says,
            "confirmed_by_code": self.confirmed,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class InvestigatorWork:
    accepted: bool
    findings: tuple[ReadClaim, ...] = ()
    steps: tuple[ReadClaim, ...] = ()


@dataclass(frozen=True, slots=True)
class AIReading:
    """One message that a model read in shadow mode."""

    message_id: str
    model: str
    # A saved answer that was played back. Nobody was asked.
    recorded: bool
    claims: tuple[ReadClaim, ...]
    # Kinds that only the model saw, and care that only the model asks for.
    only_the_model: tuple[str, ...]
    more_care: tuple[str, ...]

    @classmethod
    def from_receipt(cls, message_id: str, receipt: Mapping[str, Any]) -> "AIReading":
        differences = receipt["differences"]
        return cls(
            message_id=message_id,
            model=str(receipt["served_model"] or receipt["requested_model"]),
            recorded=bool(receipt["recorded_answer"]),
            claims=tuple(
                ReadClaim(
                    f"{item['kind']}={item['certainty']}",
                    item["verdict"] == "supported",
                    (str(item["verdict"]), *([str(item["reason"])] if item["reason"] else [])),
                )
                for item in receipt["ai"]["claims"]
            ),
            only_the_model=tuple(
                str(item["kind"])
                for item in receipt["ai"]["claims"]
                if item["kind"] in differences["only_ai"] and item["verdict"] in CHECKED_VERDICTS
            ),
            more_care=tuple(str(item) for item in differences["care_only_the_ai_asks_for"]),
        )


def describe_contribution(
    readings: Sequence[AIReading],
    suggested: Sequence[EvidenceConnection],
    investigator: InvestigatorWork | None,
    *,
    outdated: bool,
) -> dict[str, object]:
    adds = [
        f"claim_that_only_the_model_read:{kind}"
        for reading in readings
        for kind in reading.only_the_model
    ]
    adds += [f"care_that_only_the_model_asks_for:{x}" for item in readings for x in item.more_care]
    adds += [f"connection_through_the_model:{item.key}" for item in suggested]
    if investigator is None:
        result = "no_model_was_asked"
    elif not investigator.accepted:
        result = "answer_was_not_accepted"
    elif outdated:
        result = "answer_is_about_older_evidence"
    else:
        # Every finding and step that code can accept is one that the rules can derive.
        result = "confirmed_and_known_to_the_rules"
    return {
        "version": CONTRIBUTION_VERSION,
        "message_readings": [
            {
                "message_id": item.message_id,
                "model": item.model,
                "recorded_answer": item.recorded,
                "claims": [claim.as_dict() for claim in item.claims],
            }
            for item in readings
        ],
        # Marked as suggestions, each with the part that only a model vouches for.
        "suggested_connections": [item.as_dict() for item in suggested],
        "investigator": {
            "result": result,
            "findings": [item.as_dict() for item in investigator.findings] if investigator else [],
            "steps": [item.as_dict() for item in investigator.steps] if investigator else [],
        },
        "adds_to_the_rules": list(dict.fromkeys(adds)),
        "meaningful": bool(adds),
        "allowed_to_act": False,
    }
