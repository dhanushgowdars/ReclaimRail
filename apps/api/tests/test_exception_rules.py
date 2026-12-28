"""The second opinion: when is a person really needed? It never decides (AR-06)."""

import inspect
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.domain.exceptions import rules
from app.domain.exceptions.rules import (
    Agreement,
    ExceptionReason,
    ShadowAnswer,
    StepFacts,
    count,
    exception_reasons,
    in_order,
)

LIMIT = 1_000_000
CALM = StepFacts(499_00, "INR", False, False, False, False, True)
NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)


def answer(*reasons: ExceptionReason, asked: bool = True, minutes: int = 60) -> ShadowAnswer:
    return ShadowAnswer(
        action_id=uuid4(),
        approval_id=uuid4() if asked else None,
        person_decides=asked,
        evidence_sha256="a" * 64,
        today_reasons=("uncertain_failure",) if asked else (),
        shadow_reasons=reasons,
        limit_minor=LIMIT,
        amount_minor=499_00,
        currency="INR",
        asked_at=NOW if asked else None,
        expires_at=NOW + timedelta(minutes=minutes) if asked else None,
        looked_at=NOW,
    )


def test_a_small_and_clear_step_is_no_exception() -> None:
    assert exception_reasons(CALM, limit_minor=LIMIT) == ()


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        ("money_may_have_arrived", ExceptionReason.POSSIBLE_DOUBLE_PAYMENT),
        ("evidence_conflicts", ExceptionReason.CONFLICTING_EVIDENCE),
        ("dispute_reported", ExceptionReason.DISPUTE),
        ("customer_message_open", ExceptionReason.CUSTOMER_MESSAGE_OPEN),
    ],
)
def test_each_fact_alone_is_a_reason_and_not_knowing_it_is_one_too(
    field: str, reason: ExceptionReason
) -> None:
    assert exception_reasons(replace(CALM, **{field: True}), limit_minor=LIMIT) == (reason,)
    unknown = exception_reasons(replace(CALM, **{field: None}), limit_minor=LIMIT)
    assert unknown == (ExceptionReason.EVIDENCE_INCOMPLETE,)


@pytest.mark.parametrize("checked", [False, None])
def test_an_order_that_is_not_checked_is_a_reason(checked: bool | None) -> None:
    found = exception_reasons(replace(CALM, orders_checked=checked), limit_minor=LIMIT)
    assert found == (ExceptionReason.EVIDENCE_INCOMPLETE,)


def test_the_limit_begins_where_todays_rule_begins() -> None:
    below = replace(CALM, amount_minor=LIMIT - 1)
    assert exception_reasons(below, limit_minor=LIMIT) == ()
    at_limit = exception_reasons(replace(CALM, amount_minor=LIMIT), limit_minor=LIMIT)
    assert at_limit == (ExceptionReason.AMOUNT_ABOVE_LIMIT,)
    # The limit is in rupees. 9,000 of another currency can be far more.
    foreign = exception_reasons(replace(CALM, currency="USD"), limit_minor=LIMIT)
    assert foreign == (ExceptionReason.EVIDENCE_INCOMPLETE,)


def test_a_limit_or_an_amount_that_means_nothing_is_refused() -> None:
    with pytest.raises(ValueError, match="limit"):
        exception_reasons(CALM, limit_minor=0)
    with pytest.raises(ValueError, match="amount"):
        replace(CALM, amount_minor=0)


def test_who_decides_does_not_depend_on_the_shadow() -> None:
    quiet, loud = answer(), answer(ExceptionReason.DISPUTE)
    assert quiet.person_decides and loud.person_decides
    assert (quiet.agreement, loud.agreement) == (Agreement.ONLY_TODAY, Agreement.BOTH_ASK)
    missed, passed = answer(ExceptionReason.DISPUTE, asked=False), answer(asked=False)
    assert not missed.person_decides and not passed.person_decides
    assert (missed.agreement, passed.agreement) == (Agreement.ONLY_SHADOW, Agreement.NEITHER)


def test_the_list_leaves_nobody_out() -> None:
    plain, late = answer(minutes=5), answer(ExceptionReason.AMOUNT_ABOVE_LIMIT, minutes=90)
    soon = answer(ExceptionReason.AMOUNT_ABOVE_LIMIT, minutes=10)
    double = answer(ExceptionReason.POSSIBLE_DOUBLE_PAYMENT, minutes=900)
    assert in_order([plain, late, soon, double]) == (double, soon, late, plain)


def test_two_looks_at_one_step_are_one_task_and_the_newest_counts() -> None:
    first = answer()
    second = replace(
        first,
        shadow_reasons=(ExceptionReason.DISPUTE,),
        evidence_sha256="b" * 64,
        looked_at=NOW + timedelta(minutes=1),
    )
    for each in ([first, second], [second, first]):
        found = count([*each, answer(asked=False)])
        assert (found.steps, found.asked_today, found.would_be_asked) == (2, 1, 1)
        assert found.agreement[Agreement.BOTH_ASK] == found.agreement[Agreement.NEITHER] == 1
        assert found.reasons[ExceptionReason.DISPUTE] == 1
    assert first.key != second.key and first.key == replace(first, looked_at=NOW).key
    with pytest.raises(ValueError, match="apart"):
        count([replace(first, rule_version="exceptions.v0")])


def test_the_rule_cannot_reach_anything_that_decides() -> None:
    source = inspect.getsource(rules)
    assert "app.services" not in source and "app.db" not in source
    assert isinstance(answer().action_id, UUID)
