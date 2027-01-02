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
    "the_payment_was_returned": (
        "Our records show a successful payment, and that all of it was returned."
    ),
    "some_money_was_returned": (
        "Our records show a successful payment, and that some of the money was returned."
    ),
    "a_refund_is_not_clear": (
        "Our records show a successful payment. A refund is open or unclear, so we cannot say "
        "how much was returned."
    ),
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
    ReviewReason.SAYS_PAID: (
        "The customer may have paid. Our records did not show it when the message was read."
    ),
    ReviewReason.DISPUTE: "The customer objects or wants money back. Only the shop can answer.",
    ReviewReason.CONTRADICTS_ITSELF: "The message says two things that do not fit together.",
    ReviewReason.EVIDENCE_CONFLICT: "The message and our records disagreed when it was read.",
    ReviewReason.UNSURE_STOP: "The customer may want no more messages.",
    ReviewReason.TOO_MANY_MESSAGES: "Very many messages came today.",
    ReviewReason.NOT_UNDERSTOOD: "Not everything in the message was understood.",
    ReviewReason.MODEL_GAVE_NO_ANSWER: ("Contact waited for the model, and no usable answer came."),
    ReviewReason.MONEY_RETURNED: (
        "The customer paid. When the message was read, our records showed a refund, or one that "
        "was open or unclear."
    ),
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
ADDED_NOTHING: Final = "A model read it as well. It added nothing."
ASKED_FOR_CARE: Final = "A model read it as well and asked for more care. That was added."
SHOWN_AFTERWARDS: Final = "What a model read is shown after your decision."
REPLAYED: Final = "A saved answer was played back. No model was asked. It changed nothing."

STOP: Final = "Contact about this payment has ended."
STOP_UNTIL_A_NEW_YES: Final = "This message ended contact. A person recorded a new yes later."
WAITS_FOR_THE_DAY: Final = "Contact waits for the day that the customer named."
WAITS_FOR_THE_MODEL: Final = "Contact waits until the model has answered."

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

    # "ended", "waits" or "goes_on": what holds now.
    contact: str
    # This message ended contact. A later yes does not change that, only ``contact``.
    stopped: bool
    # A person has read it.
    resolved: bool
    # The answer of the model was a saved one.
    replayed: bool
    payment_check_requested: bool
    needs_person: bool
    review_reasons: tuple[str, ...]
    ai_review_reasons: tuple[str, ...]
    # "read_the_message", "is_it_a_stop", "which_day".
    questions: tuple[str, ...]
    ai_outcome: ReaderOutcome
    # A reading that could add care, and what it left unread.
    assisted: bool
    # It changed something: a hold, or a look at the payment.
    added: bool
    unread: tuple[str, ...]
    # A person has said whether it is a stop.
    decided_about_stop: bool = False
    # Contact waits because a model that may add care has not answered.
    waits_for_the_model: bool = False
    # A person decides first. Then nothing here may tell that a model read it, or what.
    shown_afterwards: bool = False


def _detected(rules: Sequence[ReadClaim], model: Sequence[ReadClaim]) -> tuple[Detected, ...]:
    """Every claim, the ones of the rules first. The same claim of both is one line.

    Two are the same only if our records say the same about them. So nothing hides a conflict.
    """

    def same(one: ReadClaim, other: ReadClaim) -> bool:
        return (one.kind, one.certainty, one.verdict, one.reason) == (
            other.kind,
            other.certainty,
            other.verdict,
            other.reason,
        )

    found = [("rules", claim) for claim in rules]
    for claim in model:
        place = next(
            (at for at, (who, known) in enumerate(found) if who != "model" and same(known, claim)),
            None,
        )
        if place is None:
            found.append(("model", claim))
        else:
            found[place] = ("both", found[place][1])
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
        for who, claim in found
    )


def _next_step(state: MessageState) -> str:
    reasons = set(state.review_reasons) if state.needs_person else set()
    if "is_it_a_stop" not in state.questions and state.decided_about_stop:
        reasons.discard(ReviewReason.UNSURE_STOP)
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
    if ReviewReason.MONEY_RETURNED in reasons:
        return (
            "Check at Razorpay whether and how much was returned. Then answer the customer as the "
            "shop. Nothing is refunded here."
        )
    if reasons:
        return "Read the message and answer the customer as the shop."
    if state.needs_person:
        return "It is decided whether this is a stop. Now mark the message as read."
    if "which_day" in state.questions:
        return "Confirm the day that the customer names, or refuse it."
    if state.contact == "ended":
        return "Nothing. Contact about this payment has ended."
    if state.waits_for_the_model and state.contact == "waits":
        return (
            "Nothing yet. If no usable answer comes, a person gets this message. "
            "A person may also read it now."
        )
    if state.contact == "waits":
        return "Nothing. Contact waits for the day that the customer named."
    return "Nothing. The usual rules go on."


def _acknowledgement(state: MessageState, claims: Iterable[ReadClaim]) -> str:
    words = [NO_MORE] if state.stopped and state.contact == "ended" else []
    paid = [claim for claim in claims if claim.kind in PAID_KINDS]
    # Said only while it is true: a model without an effect starts no check, and a check ends
    # when our records confirm the payment or a person has read the message.
    if (
        state.payment_check_requested
        and not state.resolved
        and paid
        and not any(claim.verdict == ClaimVerdict.SUPPORTED for claim in paid)
    ):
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
    if state.stopped:
        done.append(STOP if state.contact == "ended" else STOP_UNTIL_A_NEW_YES)
    if state.payment_check_requested:
        done.append("A new look at the payment at Razorpay was asked for.")
    if state.needs_person:
        done.append("No new link or message for this purchase until a person has read it.")
    elif state.contact == "waits":
        done.append(WAITS_FOR_THE_MODEL if state.waits_for_the_model else WAITS_FOR_THE_DAY)
    if state.shown_afterwards:
        ai = SHOWN_AFTERWARDS
    elif state.replayed:
        ai = REPLAYED
    elif state.ai_outcome is not ReaderOutcome.READ:
        ai = AI_PART[state.ai_outcome]
    elif not state.assisted:
        ai = COMPARED
    else:
        ai = ASKED_FOR_CARE if state.added else ADDED_NOTHING
    why = [
        WHY[ReviewReason(item)]
        + (
            " Only the model saw this."
            if item in state.ai_review_reasons and item != ReviewReason.MODEL_GAVE_NO_ANSWER
            else ""
        )
        for item in (state.review_reasons if state.needs_person else ())
    ]
    if (
        "is_it_a_stop" in state.questions
        and ReviewReason.UNSURE_STOP not in state.review_reasons
        and not state.shown_afterwards
    ):
        why.append(ONLY_A_MODEL)
    return MessageExplanation(
        detected=detected,
        uncertain=(*uncertain, *unread),
        done=tuple(done) or ("Nothing was changed.",),
        why_a_person=tuple(why),
        next_step=_next_step(state),
        ai=ai,
        acknowledgement=_acknowledgement(state, (*rules, *(model if state.assisted else ()))),
    )
