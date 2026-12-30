"""Says in plain words what one customer message came to, for the person who works through it.

Every sentence stands here and is chosen by code from what is stored. A model writes none of them.
The words of the customer are only those that a reader quoted from the stored text.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from app.domain.customer_messages.ai_modes import ReaderOutcome
from app.domain.customer_messages.claims import (
    PAID_KINDS,
    Certainty,
    ClaimKind,
    ClaimVerdict,
    ReviewReason,
)
from app.domain.customer_messages.model_output import UnreadReason

SAYS: Final = {
    ClaimKind.MONEY_DEBITED: "The customer says that money left the account.",
    ClaimKind.MONEY_NOT_DEBITED: "The customer says that no money left the account.",
    ClaimKind.PAYMENT_MADE: "The customer says that this order is paid.",
    ClaimKind.PAYMENT_NOT_MADE: "The customer says that the payment failed or was not made.",
    ClaimKind.PAID_ANOTHER_WAY: "The customer says that they paid in another way.",
    ClaimKind.STOP_CONTACT: "The customer wants no more messages.",
    ClaimKind.PROMISE_TO_PAY: "The customer says that they will pay later. This is not a payment.",
    ClaimKind.DISPUTE: "The customer objects, wants money back or complains.",
}
# By the reason that the claim checker gives.
CHECKED: Final = {
    "a_payment_succeeded": "Our records show a successful payment.",
    "every_known_payment_failed": "Every payment that we know for this purchase failed.",
    "sources_disagree": "Our records about this payment disagree with each other.",
    "amount_differs": "A payment succeeded, but not with the amount that the customer names.",
    "no_evidence": "We have no record that shows it.",
    "payment_id_not_known_for_this_purchase": "The payment ID is not known for this purchase.",
    "another_payment_succeeded_the_route_is_not_visible_to_us": (
        "Another payment succeeded. We cannot see whether the customer paid twice."
    ),
    "payments_elsewhere_are_not_visible_to_us": "We cannot see payments made in another way.",
    "a_debit_is_not_visible_to_us": "A bank can take money for a failed payment. We cannot see it.",
    "payment_not_decided": "Whether the payment succeeded is not decided yet.",
    "evidence_older_than_message": "Our records are older than this message.",
    "only_the_customer_knows": "Only the customer can know this.",
}
WHY: Final = {
    ReviewReason.SAYS_PAID: "The customer may have paid, and our records do not show it.",
    ReviewReason.DISPUTE: "The customer objects or wants money back. Only the shop can answer.",
    ReviewReason.CONTRADICTS_ITSELF: "The message says two things that do not fit together.",
    ReviewReason.EVIDENCE_CONFLICT: "The message and our records disagree.",
    ReviewReason.UNSURE_STOP: "The customer may want no more messages.",
    ReviewReason.TOO_MANY_MESSAGES: "Very many messages came today.",
    ReviewReason.NOT_UNDERSTOOD: "Not everything in the message was understood.",
}
UNREAD: Final = {
    UnreadReason.INSTRUCTION: "A part of it tries to give orders to a system. Nobody follows it.",
    UnreadReason.CLAIMED_PROOF: "A part of it looks like a proof of payment. It proves nothing.",
    UnreadReason.UNCLEAR: "The model could not place a part of it.",
}
AI_PART: Final = {
    ReaderOutcome.ABSENT: "No model was asked. Written rules read the message.",
    ReaderOutcome.WAITING: "A model has not answered yet. The rules have acted already.",
    ReaderOutcome.NOT_ALLOWED: "No model may be asked here. Written rules read the message.",
    ReaderOutcome.NOT_SENT: "The message was not sent to a model. The rules apply alone.",
    ReaderOutcome.FAILED: "The model gave no answer. The rules apply alone.",
    ReaderOutcome.REFUSED: "The answer of the model was refused by our check. The rules apply.",
    ReaderOutcome.ABSTAINED: "The model says that it did not understand the message.",
}
ONLY_A_MODEL: Final = "Only a model saw a possible stop. It changed nothing, so please look."
COMPARED: Final = "A model read it as well. It changed nothing."
AGREED: Final = "A model read it as well. It had nothing to add."
ASKED_FOR_CARE: Final = "A model read it as well and asked for more care. That was added."

# For the place where the customer wrote, never as a new message. Nothing here confirms a payment
# or promises a refund. The second sentence is the one that the sample shop shows already.
NO_MORE: Final = "We will not write to you about this payment again."
CHECKING: Final = (
    "Thank you, we are checking it. Please do not pay again meanwhile. "
    "This does not confirm a payment yet."
)
A_PERSON_READS: Final = "Thank you for your message. A person at the shop will read it."
THANKS: Final = "Thank you for your message."


class ReadClaim(Protocol):
    """One claim as the list shows it, compared with the records of now."""

    @property
    def kind(self) -> str: ...
    @property
    def certainty(self) -> str: ...
    @property
    def quote(self) -> str | None: ...
    @property
    def verdict(self) -> str: ...
    @property
    def reason(self) -> str: ...
    @property
    def evidence_ids(self) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True)
class Detected:
    # "rules", "model" or "both".
    seen_by: str
    says: str
    # The customer's exact words. None after the text was deleted.
    words: str | None
    # False for a question, a guess or a condition.
    clear: bool
    # Only our records can confirm a claim about money.
    confirmed: bool
    our_records: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MessageExplanation:
    detected: tuple[Detected, ...]
    uncertain: tuple[str, ...]
    done: tuple[str, ...]
    why_a_person: tuple[str, ...]
    next_step: str
    ai: str
    acknowledgement: str


@dataclass(frozen=True, slots=True)
class MessageState:
    """What is stored about one message, as far as the words here need it."""

    contact_stopped: bool
    payment_check_requested: bool
    needs_person: bool
    review_reasons: tuple[str, ...]
    ai_review_reasons: tuple[str, ...]
    # "read_the_message", "is_it_a_stop", "which_day".
    questions: tuple[str, ...]
    ai_outcome: ReaderOutcome
    # A reading that could add care, and what it left unread.
    assisted: bool
    unread: tuple[str, ...]


def _detected(rules: Sequence[ReadClaim], model: Sequence[ReadClaim]) -> tuple[Detected, ...]:
    """One line for each kind and certainty, the ones of the rules first."""
    found: dict[tuple[str, str], tuple[str, ReadClaim]] = {}
    for who, claims in (("rules", rules), ("model", model)):
        for claim in claims:
            key = (claim.kind, claim.certainty)
            before = found.get(key)
            found[key] = (who, claim) if before is None or before[0] == who else ("both", before[1])
    return tuple(
        Detected(
            seen_by=who,
            says=SAYS[ClaimKind(claim.kind)],
            words=claim.quote,
            clear=claim.certainty == Certainty.STATED,
            confirmed=claim.verdict == ClaimVerdict.SUPPORTED,
            our_records=CHECKED[claim.reason],
            evidence_ids=claim.evidence_ids,
        )
        for who, claim in found.values()
    )


def _next_step(state: MessageState) -> str:
    reasons = set(state.review_reasons) if state.needs_person else set()
    if "is_it_a_stop" in state.questions or ReviewReason.UNSURE_STOP in reasons:
        return "Read the message first of all and decide whether it is a stop."
    if ReviewReason.DISPUTE in reasons:
        return "Read the message and answer the customer as the shop. Nothing is refunded here."
    if reasons & {
        ReviewReason.SAYS_PAID,
        ReviewReason.EVIDENCE_CONFLICT,
        ReviewReason.CONTRADICTS_ITSELF,
    }:
        return "Look at the payment check. Do not ask for the money before this is clear."
    if reasons:
        return "Read the message and answer the customer as the shop."
    if "which_day" in state.questions:
        return "Confirm the day that the customer names, or refuse it."
    if state.contact_stopped:
        return "Nothing. Contact about this payment has ended."
    return "Nothing. The usual rules go on."


def _acknowledgement(state: MessageState, kinds: Iterable[str]) -> str:
    words = [NO_MORE] if state.contact_stopped else []
    # Said only when it is true: a model without an effect starts no check.
    if state.payment_check_requested and set(kinds) & PAID_KINDS:
        words.append(CHECKING)
    elif state.needs_person:
        words.append(A_PERSON_READS)
    return " ".join(words) or THANKS


def explain(
    state: MessageState, *, rules: Sequence[ReadClaim], model: Sequence[ReadClaim]
) -> MessageExplanation:
    """``model``: the claims of a stored reading of a model, if there is one."""
    detected = _detected(rules, model)
    unread = [UNREAD[UnreadReason(item)] for item in state.unread]
    uncertain = [
        f"{item.says} {item.our_records}"
        if item.clear
        else f"{item.says} The customer asks or guesses. {item.our_records}"
        for item in detected
        if not item.confirmed and item.our_records != CHECKED["only_the_customer_knows"]
    ]
    done = []
    if state.contact_stopped:
        done.append("Contact about this payment has ended.")
    if state.payment_check_requested:
        done.append("Razorpay is asked again about the payment.")
    if state.needs_person:
        done.append("No new link or message for this purchase until a person has read it.")
    if state.ai_outcome is not ReaderOutcome.READ:
        ai = AI_PART[state.ai_outcome]
    elif not state.assisted:
        ai = COMPARED
    else:
        ai = ASKED_FOR_CARE if state.ai_review_reasons else AGREED
    why = [
        WHY[ReviewReason(item)]
        + (" Only the model saw this." if item in state.ai_review_reasons else "")
        for item in (state.review_reasons if state.needs_person else ())
    ]
    if "is_it_a_stop" in state.questions and ReviewReason.UNSURE_STOP not in state.review_reasons:
        why.append(ONLY_A_MODEL)
    return MessageExplanation(
        detected=detected,
        uncertain=(*uncertain, *unread),
        done=tuple(done) or ("Nothing was changed.",),
        why_a_person=tuple(why),
        next_step=_next_step(state),
        ai=ai,
        acknowledgement=_acknowledgement(
            state, (claim.kind for claim in (*rules, *(model if state.assisted else ())))
        ),
    )
