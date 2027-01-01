"""The one sentence of the pay page: which failures may have one, and which options come from it."""

from collections import Counter
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.domain.payments.diagnosis import AttemptDiagnosis, CauseStatus, FailedAttempt
from app.domain.recovery.hints import SENTENCES, hint_for
from app.domain.recovery.original_order import (
    AddressPage,
    CheckoutStart,
    OrderFacts,
    PageAnswer,
    address_page,
)
from app.domain.strategy.options import (
    NO_CONTACT,
    Hint,
    RecoveryOption,
    Route,
    Timing,
    hint_of,
    short_list,
)
from app.integrations.razorpay.error_catalog import _CARDS, REASONS, diagnose_attempt

NOW = datetime(2027, 1, 1, tzinfo=UTC)
FACTS = OrderFacts(shop_name="Asha Books", order_reference="A-1", amount_minor=100, currency="INR")
CHECKOUT = CheckoutStart(key_id="rzp_test_abc", order_id="order_Abc123")
TABLES = {"upi": REASONS, "card": _CARDS}
EVERY = [(method, reason) for method, table in TABLES.items() for reason in table]


def failed(reason: str | None, method: str | None = "upi") -> AttemptDiagnosis:
    return diagnose_attempt(FailedAttempt("a", NOW, method=method, error_reason=reason))


@pytest.mark.parametrize(
    ("reason", "advised"),
    [
        # A cause that looks like a hint, and Razorpay advises something else (T-185).
        ("otp_attempts_exceeded", "try_later"),
        ("pin_attempts_exceeded", "try_later"),
        ("bank_cutoff_in_progress", "try_again"),
        ("bank_not_available", "try_again"),
        # Here Razorpay does advise another way. The owner wants no hint after a risk check.
        ("payment_risk_check_failed", "other_method"),
    ],
)
def test_these_five_get_no_hint_although_their_cause_has_one(reason: str, advised: str) -> None:
    found = failed(reason)
    assert found.documented_cause is not None
    assert hint_of(found.documented_cause.value) in SENTENCES
    assert advised in found.advice
    assert hint_for(found) is Hint.NONE


def test_over_the_whole_table_a_hint_is_always_what_razorpay_advises() -> None:
    given = Counter[Hint]()
    for method, reason in EVERY:
        found = failed(reason, method)
        hint = hint_for(found)
        given[hint] += 1
        if hint is Hint.NONE:
            continue
        assert found.status is CauseStatus.DOCUMENTED, reason
        assert hint.value in {step.value for step in found.advice}, reason
        assert hint is hint_of(found.possible_causes[0].value), reason
    assert set(given) == {Hint.NONE, *SENTENCES}
    assert given[Hint.OTHER_METHOD] == 34 and given[Hint.CORRECT_DETAILS] == 13


def test_nothing_known_or_only_likely_gives_no_hint() -> None:
    assert hint_for(failed(None)) is hint_for(failed("never_heard_of")) is Hint.NONE
    several = [reason for reason, known in REASONS.items() if len(known.causes) > 1]
    assert several
    for reason in several:
        if failed(reason).status is not CauseStatus.DOCUMENTED:
            assert hint_for(failed(reason)) is Hint.NONE, reason


def test_the_sentences_name_no_reason_and_no_company() -> None:
    for words in SENTENCES.values():
        for never in ("bank", "declin", "fund", "limit", "razorpay", "pin", "fail", "_"):
            assert never not in words.lower()


def test_only_an_open_page_shows_one_and_only_our_words() -> None:
    page = address_page(PageAnswer.OPEN, order=FACTS, checkout=CHECKOUT, hint=Hint.OTHER_METHOD)
    assert page.model_dump(mode="json")["hint"] == "You can also pay in another way."
    for answer in set(PageAnswer) - {PageAnswer.OPEN, PageAnswer.NOT_FOUND}:
        with pytest.raises(ValidationError):
            address_page(answer, order=FACTS, hint=Hint.OTHER_METHOD)
    with pytest.raises(ValidationError):
        AddressPage.model_validate(page.model_dump() | {"hint": "Your bank said no."})
    for hint in set(Hint) - set(SENTENCES):
        shown = address_page(PageAnswer.OPEN, order=FACTS, checkout=CHECKOUT, hint=hint)
        # Not even an empty field: without a hint the answer is the one from before.
        assert list(shown.model_dump(mode="json"))[-2:] == ["order", "checkout"]
        assert "hint" not in shown.model_dump_json()


FIXED = RecoveryOption(Route.ORIGINAL_ORDER, Hint.NONE, Timing.FIRST_ALLOWED)
HINTED = RecoveryOption(Route.ORIGINAL_ORDER, Hint.OTHER_METHOD, Timing.FIRST_ALLOWED)


def test_the_step_without_the_hint_can_be_compared_with_the_one_that_has_it() -> None:
    """T-186: before, the fixed rule stood twice on this place and its own control was missing."""
    assert short_list(fixed=HINTED, allowed=(HINTED, FIXED, NO_CONTACT), cause="limit_reached") == (
        HINTED,
        FIXED,
        NO_CONTACT,
    )
    # Without the plain step among the allowed ones it is not on the list either.
    assert short_list(fixed=HINTED, allowed=(HINTED, NO_CONTACT), cause="limit_reached") == (
        HINTED,
        NO_CONTACT,
    )


@pytest.mark.parametrize("cause", ["limit_reached", "wrong_details", "no_bank_answer", "unclear"])
def test_a_plain_fixed_rule_gives_the_lists_from_before(cause: str) -> None:
    hint = hint_of(cause)
    said = (RecoveryOption(Route.ORIGINAL_ORDER, hint, Timing.FIRST_ALLOWED),)
    everything = (FIXED, HINTED, NO_CONTACT, *said)
    found = short_list(fixed=FIXED, allowed=everything, cause=cause)
    assert found == (FIXED, *(said if hint is not Hint.NONE else ()), NO_CONTACT)
