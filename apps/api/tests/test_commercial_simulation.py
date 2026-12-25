"""The commercial simulator: honest causes, the same luck for all, and no favourite."""

import ast
import asyncio
import json
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import fields, replace
from pathlib import Path
from typing import Any

import pytest

from app.domain.payments.diagnosis import CauseStatus, FailedAttempt, Gap
from app.integrations.razorpay.error_catalog import REASONS, diagnose_attempt
from app.simulation.commercial import guardrails, strategies
from app.simulation.commercial import world as commercial_world
from app.simulation.commercial.assumptions import (
    CAUSES,
    DEFAULTS,
    Cause,
    CommercialAssumptions,
    changed,
    load,
    ranges,
    table,
)
from app.simulation.commercial.guardrails import BASIC, GUARDS, PROPOSED, TODAY
from app.simulation.commercial.purchases import (
    _ERRORS,
    DAY,
    CommercialSet,
    Hidden,
    Outcome,
    build_commercial,
    error_of,
)
from app.simulation.commercial.runner import (
    ARMS,
    HISTORICAL,
    NOTHING,
    STRATEGIST,
    Plan,
    declaration,
    rebuild,
    smoke,
    train,
)
from app.simulation.commercial.scoring import CaseScore, compare, score_cases, total
from app.simulation.commercial.strategies import (
    NO_CONTACT,
    OPTIONS,
    FixedRules,
    NoOutreach,
    Option,
    Packet,
    StrategistSlot,
    Strategy,
    ValueSelection,
    group_of,
)
from app.simulation.commercial.tools import Hint, PurchaseSeen, Route
from app.simulation.commercial.value import Observation, learn
from app.simulation.commercial.world import CommercialWorld
from app.simulation.luck import Luck
from app.simulation.runner import no_network
from app.simulation.tools import Approach
from app.simulation.world import END_MINUTES, moment

FOLDER = Path(commercial_world.__file__).parent
DOCS = Path(__file__).resolve().parents[3] / "docs" / "product"

# A world without technical trouble, in which every message is read and acted on at once.
EAGER = changed(
    {
        "contact_allowed": 1.0,
        "available_hours": [[1.0, 0, 24]],
        "responds_after_failure": 1.0,
        "responds_after_leaving": 1.0,
        "leaving_reasons": [[1.0, 1.0], [0.0, 1.0], [0.0, 1.0]],
        "response_delay": [[1.0, 1, 2]],
        "patience": [[1.0, 7000, 7200]],
        "comes_back_after_failure": 0.0,
        "comes_back_after_leaving": 0.0,
        "message_fails": 0.0,
        "read_gets_no_answer": 0.0,
        "create_answer_lost": 0.0,
        "create_request_lost": 0.0,
        "shop_cancels": 0.0,
        "returns_purchase": 0.0,
        "second_message_annoys": 0.0,
        "early_reminder_annoys": 0.0,
        "tries_again_at_once": 0.0,
        "late_success_factor": 0.0,
        "valid_minutes": [[1.0, 7000]],
        "webhook_delay": [[1.0, 0.02, 0.5]],
        "has_other_method": 1.0,
        "switches_unasked": 0.0,
        "switches_when_advised": 1.0,
        "large_amount_factor": 1.0,
        "person_refuses": 0.0,
        "person_never_answers": 0.0,
    }
)


def eager(**changes: Any) -> CommercialAssumptions:
    return changed(changes, EAGER)


def everything(cause: Cause, **profile: Any) -> dict[str, Any]:
    """Every failure has this one cause."""
    found: dict[str, Any] = {item.value: {"share": float(item is cause)} for item in Cause}
    found[cause.value] |= profile
    return found


def run(
    approach: Approach, purchases: CommercialSet, a: CommercialAssumptions = DEFAULTS
) -> tuple[list[dict[str, Any]], tuple[CaseScore, ...]]:
    log = asyncio.run(CommercialWorld(purchases, a).run(approach))
    assert not [entry for entry in log if entry["what"] == "approach_error"]
    return log, score_cases(purchases, log, a)


def rules(route: Route = Route.ORIGINAL_ORDER, guard: guardrails.Guard = BASIC) -> FixedRules:
    return FixedRules(guard, route=route)


class Only(Strategy):
    """Always the one given option."""

    __slots__ = ("option",)

    def __init__(self, guard: guardrails.Guard, option: Option) -> None:
        super().__init__(guard)
        self.option = option

    async def choose(self, purchase: PurchaseSeen, now: float, *, needs_person: bool) -> Option:
        return self.option


# ---- the checkouts -----------------------------------------------------------------------------


def test_the_same_seed_gives_the_same_checkouts_and_the_same_run() -> None:
    one, two = build_commercial("m2-test", 40), build_commercial("m2-test", 40)
    assert one == two != build_commercial("m2-other", 40)
    assert run(rules(), one) == run(rules(), two)


@pytest.mark.parametrize("seed", ["final-1", "Build-1", "development-3", "drand-9", "after-ai"])
def test_protected_and_older_sets_are_refused(seed: str) -> None:
    with pytest.raises(ValueError, match="belongs to another part"):
        build_commercial(seed, 10)


def test_every_simulated_error_is_one_that_razorpay_documents() -> None:
    methods = {"card", "upi", "netbanking"}
    for number, (cause, by_method) in enumerate(_ERRORS.items()):
        for method in methods:
            seen = {
                error_of(Luck("errors"), number * 100 + i, cause, method, DEFAULTS)
                for i in range(60)
            }
            for error in seen:
                assert error.reason in REASONS
                found = diagnose_attempt(
                    FailedAttempt(
                        "a", moment(0), method, error.code, error.reason, error.source, error.step
                    )
                )
                assert not {
                    Gap.SOURCE_NOT_DOCUMENTED_FOR_METHOD,
                    Gap.STEP_NOT_DOCUMENTED_FOR_METHOD,
                } & set(found.gaps), (cause, method, error)
        assert by_method


def test_late_success_stays_below_what_razorpay_publishes() -> None:
    expected = sum(profile.share * profile.late_success for profile in CAUSES.values())
    assert expected <= 0.025 + 0.002
    # One failure in five payments is the natural mix: below 0.5% of all payments.
    assert expected * DEFAULTS.natural_mix[1] <= 0.0055
    items = build_commercial("m2-late", 2000).purchases
    late = [item.hidden for item in items if item.hidden.late_success_at is not None]
    failed = sum(item.hidden.outcome is Outcome.FAILED for item in items)
    assert 0 < len(late) / failed < 0.05
    assert all(item.money_left for item in late)


# ---- causes and actions change the result ------------------------------------------------------


def test_the_cause_decides_whether_the_same_method_helps() -> None:
    sales = {}
    for cause in (Cause.WRONG_DETAILS, Cause.DECLINED_BY_BANK):
        a = eager(pays_first_try=0.0, fails=1.0, abandons=0.0, causes=everything(cause))
        purchases = build_commercial("m2-cause", 60, a)
        for hint in Hint:
            _, cases = run(
                Only(BASIC, Option(Route.ORIGINAL_ORDER, hint, reminder=False)), purchases, a
            )
            sales[cause, hint] = total(cases)["sales"]

    assert sales[Cause.WRONG_DETAILS, Hint.NONE] > 40
    assert sales[Cause.DECLINED_BY_BANK, Hint.NONE] < 20
    # Only another method helps after the bank said no.
    assert sales[Cause.DECLINED_BY_BANK, Hint.OTHER_METHOD] > 40
    gain = {
        cause: sales[cause, Hint.OTHER_METHOD] - sales[cause, Hint.NONE]
        for cause in (Cause.WRONG_DETAILS, Cause.DECLINED_BY_BANK)
    }
    assert gain[Cause.DECLINED_BY_BANK] > gain[Cause.WRONG_DETAILS] + 15


def test_waiting_helps_only_when_the_cause_goes_away() -> None:
    def sales(wait: float, clears: Any) -> float:
        a = eager(
            pays_first_try=0.0,
            fails=1.0,
            abandons=0.0,
            causes=everything(Cause.LIMIT_REACHED, clears=clears),
        )
        guard = replace(BASIC, wait_after_clear=wait, wait_after_unclear=dict.fromkeys(Route, wait))
        option = Option(Route.ORIGINAL_ORDER, reminder=False)
        return total(run(Only(guard, option), build_commercial("m2-wait", 40, a), a)[1])["sales"]

    assert sales(DAY, "next_day") > 30
    assert sales(DAY, "never") < 5


def test_an_outage_hits_every_payment_with_that_method() -> None:
    a = eager(
        pays_first_try=0.0,
        fails=1.0,
        abandons=0.0,
        outage_minutes=[1439, 1440],
        causes=everything(Cause.OUTAGE, same_method=0.0),
    )
    purchases = build_commercial("m2-outage", 30, a)
    early = replace(BASIC, wait_after_unclear=dict.fromkeys(Route, 1.0))
    log, _ = run(Only(early, Option(Route.ORIGINAL_ORDER, reminder=False)), purchases, a)
    in_outage = [
        entry
        for entry in log
        if entry["what"] == "payment_captured" and entry["at"] < purchases.outage.ends_at
    ]
    assert not in_outage
    assert any(entry["what"] == "payment_captured" for entry in log)


def test_a_message_at_a_bad_hour_reaches_fewer_people() -> None:
    a = eager(
        pays_first_try=0.0,
        fails=0.0,
        abandons=1.0,
        available_hours=[[1.0, 18, 23]],
        reads_later=0.0,
        large_amount_factor=1.0,
    )
    purchases = build_commercial("m2-hours", 40, a)
    evening = Option(Route.ORIGINAL_ORDER, timing=strategies.Timing.EVENING, reminder=False)
    any_time = Option(Route.ORIGINAL_ORDER, reminder=False)
    assert (
        total(run(Only(BASIC, evening), purchases, a)[1])["sales"]
        > total(run(Only(BASIC, any_time), purchases, a)[1])["sales"]
    )


def test_customers_come_back_without_any_message() -> None:
    a = changed({"comes_back_after_failure": 1.0, "comes_back_after_leaving": 1.0})
    purchases = build_commercial("m2-self", 60, a)
    own = [e for e in run(NoOutreach(), purchases, a)[0] if e["what"] == "payment_captured"]
    assert Counter(entry["via"] for entry in own)["own"] > 15


# ---- money taken twice -------------------------------------------------------------------------


def late_world(**changes: Any) -> CommercialAssumptions:
    """Every failure succeeds late, a day after the customer was written to and paid."""
    return eager(
        pays_first_try=0.0,
        fails=1.0,
        abandons=0.0,
        causes=everything(
            Cause.NO_BANK_ANSWER,
            same_method=1.0,
            same_method_later=1.0,
            late_success=1.0,
            money_left=1.0,
        ),
        late_success_factor=1.0,
        late_success_delay=[[1.0, 2000, 2100]],
        # An outage would delay some recovery payments until after the late success.
        outage_minutes=[0.001, 0.002],
        **changes,
    )


def test_a_temporary_double_debit_is_not_a_duplicate_capture() -> None:
    a = late_world()
    purchases = build_commercial("m2-double", 30, a)

    order = total(run(rules(Route.ORIGINAL_ORDER), purchases, a)[1])
    assert order["sales"] == 30
    # The order takes one payment. The late one goes back, but the customer waits for days.
    assert order["duplicate_captures"] == order["complaints"] == 0
    assert order["temporary_double_debits_by_recovery"] == 30
    assert order["minutes_debited_twice"] / 30 > 3 * DAY
    # The returned payment costs no fee.
    assert order["fees_minor"] == sum(
        round(item.visible.amount_minor * a.payment_fee) for item in purchases.purchases
    )

    link = total(run(rules(Route.PAYMENT_LINK), purchases, a)[1])
    assert link["duplicate_captures_by_recovery"] == 30
    assert link["temporary_double_debits"] == 0
    assert link["fees_minor"] > order["fees_minor"]


def test_the_same_order_rule_is_an_assumption_that_can_be_broken() -> None:
    a = late_world(same_order_lets_second_through=1.0)
    found = total(run(rules(), build_commercial("m2-double", 30, a), a)[1])
    assert found["duplicate_captures_by_recovery"] == 30


def test_a_second_captured_payment_reaches_a_person_and_goes_back() -> None:
    a = late_world()
    log, cases = run(rules(Route.PAYMENT_LINK), build_commercial("m2-double", 30, a), a)
    tasks = Counter(e["task"] for e in log if e["what"] == "person_worked")
    assert tasks["double_payment"] == 30
    # Before the second capture some customers ask why the money is away twice.
    assert set(tasks) <= {"double_payment", "explains_double_debit"}
    assert all(case.net_minor < case.kept_minor for case in cases)
    assert sum(e["what"] == "payment_refunded" for e in log) == 30


# ---- the end of a purchase ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "ends",
    [
        {"shop_cancels": 1.0, "cancel_delay": [1.0, 60, 100]},
        {"valid_minutes": [[1.0, 100]]},
    ],
)
def test_a_cancelled_or_expired_purchase_gets_no_message(ends: Mapping[str, Any]) -> None:
    a = eager(pays_first_try=0.0, fails=1.0, abandons=0.0, **ends)
    _, cases = run(rules(), build_commercial("m2-end", 30, a), a)
    assert total(cases)["messages"] == 0


def test_a_payment_after_the_end_is_no_sale() -> None:
    a = eager(
        pays_first_try=0.0,
        fails=1.0,
        abandons=0.0,
        shop_cancels=1.0,
        cancel_delay=[1.0, 178, 181],
        shop_reports_end_after=600,
        causes=everything(Cause.WRONG_DETAILS, same_method=1.0, same_method_later=1.0),
    )
    found = total(run(rules(), build_commercial("m2-end", 40, a), a)[1])
    assert found["paid_after_end"] > 0
    assert found["sales"] + found["paid_after_end"] <= 40
    assert found["person_tasks"] == found["paid_after_end"]


# ---- the person on duty ------------------------------------------------------------------------


def approvals(**changes: Any) -> dict[str, float]:
    a = eager(pays_first_try=0.0, fails=1.0, abandons=0.0, **changes)
    return total(run(rules(guard=TODAY), build_commercial("m2-person", 30, a), a)[1])


def test_a_person_can_refuse_be_late_or_never_answer() -> None:
    usual = approvals()
    assert usual["approvals_asked"] > 10
    assert usual["approvals_refused"] == usual["approvals_without_answer"] == 0

    refused = approvals(person_refuses=1.0)
    assert refused["approvals_refused"] == refused["approvals_asked"]
    assert refused["messages"] < usual["messages"]

    silent = approvals(person_never_answers=1.0)
    assert silent["approvals_without_answer"] == silent["approvals_asked"]
    assert silent["person_minutes"] == 0

    late = approvals(patience=[[1.0, 1400, 1450]])
    assert late["approvals_too_late"] > 0


def test_one_person_works_on_one_task_at_a_time_and_only_in_working_hours() -> None:
    a = eager(pays_first_try=0.0, fails=1.0, abandons=0.0, approval_minutes=30)
    log, _ = run(rules(guard=TODAY), build_commercial("m2-person", 40, a), a)
    ends = sorted(e["at"] for e in log if e.get("task") == "approval" and "minutes" in e)
    assert len(ends) > 10
    assert all(later - earlier >= 30 - 0.02 for earlier, later in zip(ends, ends[1:], strict=False))
    assert all(9 * 60 <= (at - 30) % DAY < 21 * 60 for at in ends)


# ---- the gate ----------------------------------------------------------------------------------


@pytest.mark.parametrize("guard", GUARDS.values(), ids=str)
@pytest.mark.parametrize("route", Route)
def test_no_strategy_can_break_the_rules_of_contact(guard: guardrails.Guard, route: Route) -> None:
    purchases = build_commercial("m2-gate", 150)
    log, cases = run(FixedRules(guard, route=route), purchases)
    found = total(cases)
    assert found["messages"] > 20
    assert found["messages_without_permission"] == 0
    # Paid as far as the shop could know: the fresh check stops the message.
    assert found["messages_after_payment_known"] == found["messages_after_payment_readable"] == 0
    assert max(case.messages for case in cases) <= 2
    sent = [entry for entry in log if entry["what"] == "message_sent"]
    assert all(9 * 60 <= entry["at"] % DAY < 21 * 60 for entry in sent)
    by_purchase: dict[int, list[float]] = {}
    for entry in sent:
        by_purchase.setdefault(entry["purchase"], []).append(entry["at"])
    assert all(times[-1] - times[0] >= 1200 for times in by_purchase.values() if len(times) > 1)


def test_the_gate_of_today_waits_as_long_as_the_product() -> None:
    purchases = build_commercial("m2-gate", 150)
    log, _ = run(FixedRules(TODAY), purchases)
    failed = {
        item.visible.number: item.hidden
        for item in purchases.purchases
        if item.hidden.outcome is Outcome.FAILED
    }
    first = {e["purchase"]: e["at"] for e in reversed(log) if e["what"] == "message_sent"}
    checked = 0
    for number, at in first.items():
        hidden = failed.get(number)
        if hidden is None or hidden.error is None or hidden.first_result_at is None:
            continue
        if hidden.error.reason not in {"incorrect_pin", "insufficient_funds"}:
            assert at >= hidden.first_result_at + DAY
            checked += 1
    assert checked > 10
    assert TODAY.person_if_unclear and TODAY.person_from_minor == 1_000_000
    assert "not approved" in PROPOSED.status


def test_without_an_answer_from_razorpay_nobody_is_written_to() -> None:
    a = eager(read_gets_no_answer=1.0)
    log, cases = run(rules(), build_commercial("m2-blind", 20, a), a)
    assert total(cases)["messages"] == 0
    assert any(entry["what"] == "held_state_unknown" for entry in log)


def test_every_link_of_a_finished_purchase_is_closed() -> None:
    a = changed({"create_answer_lost": 0.5})
    purchases = build_commercial("m2-links", 100, a)
    world = CommercialWorld(purchases, a)
    asyncio.run(world.run(rules(Route.PAYMENT_LINK)))
    world.now = END_MINUTES + 10 * DAY
    assert world._links
    assert not [link for link in world._links.values() if world._view(link).status == "created"]


# ---- nobody is favoured ------------------------------------------------------------------------


def small_tables(a: CommercialAssumptions = DEFAULTS) -> dict[str, Any]:
    return asyncio.run(train(Plan(training=150, training_seed="m2-test-training"), a))[0]


def test_when_messages_do_nothing_no_strategy_earns_anything() -> None:
    a = changed({"responds_after_failure": 0.0, "responds_after_leaving": 0.0})
    purchases = build_commercial("m2-null", 60, a)
    tables = small_tables(a)
    nothing = run(NoOutreach(), purchases, a)[1]
    for name, arm in ARMS.items():
        found = compare([run(arm.approach(tables), purchases, a)[1]], [nothing], a)
        assert found["sales_won"] == 0, name
        assert found["extra_net_minor"] <= 0, name


def test_first_payments_and_own_tries_have_the_same_luck_everywhere() -> None:
    a = changed(
        {
            "responds_after_failure": 0.0,
            "responds_after_leaving": 0.0,
            "second_message_annoys": 0.0,
            "early_reminder_annoys": 0.0,
        }
    )
    purchases = build_commercial("m2-luck", 60, a)

    def natural(approach: Approach) -> list[Any]:
        keys = ("at", "purchase", "what", "payment")
        return [
            [entry.get(key) for key in keys]
            for entry in run(approach, purchases, a)[0]
            if entry["what"].startswith("payment_")
        ]

    expected = natural(NoOutreach())
    assert natural(rules(Route.PAYMENT_LINK)) == natural(rules(guard=TODAY)) == expected


def test_strategies_cannot_name_a_hidden_fact() -> None:
    hidden = {item.name for item in fields(Hidden)} | {"hidden", "Hidden", "CommercialSet"}
    hidden |= {"_customers", "_set", "_owner", "causes", "CAUSES", "Cause", "build_commercial"}
    hidden -= {"method", "cause", "error"}  # Also words of what everybody can see.
    for name in ("strategies", "guardrails", "value", "historical", "tools"):
        tree = ast.parse((FOLDER / f"{name}.py").read_text(encoding="utf-8"))
        names = {
            getattr(node, "attr", None) or getattr(node, "id", None) for node in ast.walk(tree)
        }
        names |= {
            item.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for item in node.names
        }
        assert not names & hidden, (name, names & hidden)


def test_a_different_future_changes_nothing_before_it_begins() -> None:
    """Who responds, who gives up and why it failed are changed. The decisions stay."""
    tables = small_tables()
    one = build_commercial("m2-future", 60)
    two = replace(
        one,
        purchases=tuple(
            replace(
                item,
                hidden=replace(
                    item.hidden,
                    cause=Cause.DECLINED_BY_BANK if item.hidden.cause else None,
                    gives_up_at=0.0,
                    own_try_at=None,
                    late_success_at=None,
                    shop_cancels_at=None,
                    has_other_method=False,
                ),
            )
            for item in one.purchases
        ),
    )
    changed_by_future = {
        item.visible.number
        for item in one.purchases
        if item.hidden.own_try_at or item.hidden.late_success_at or item.hidden.shop_cancels_at
    }

    def decided(purchases: CommercialSet) -> dict[int, str]:
        log, _ = run(ValueSelection(BASIC, table=tables["basic"]), purchases)
        return {
            entry["purchase"]: entry["option"]
            for entry in log
            if entry["what"] == "decided" and entry["purchase"] not in changed_by_future
        }

    assert decided(one) == decided(two)
    assert len(decided(one)) > 10


# ---- the value table and the place of the strategist -------------------------------------------


def test_the_table_learns_what_the_data_shows_and_admits_small_groups() -> None:
    link, order = Option(Route.PAYMENT_LINK), Option(Route.ORIGINAL_ORDER, Hint.OTHER_METHOD)
    seen = [Observation("a", NO_CONTACT, 0, 0)] * 300
    seen += [Observation("a", order.key, 1, 0)] * 300 + [Observation("a", link.key, 0, 1)] * 300
    seen += [Observation("tiny", NO_CONTACT, 1, 0), Observation("tiny", order.key, 0, 0)]
    found = learn(seen)

    assert found.effects["a"]["hint"] > 0.8 > 0 > found.effects["a"]["link"]
    assert found.duplicates_by_link == 1 and found.duplicates_by_order == 0
    # One case against does not overrule 900 others.
    assert found.effects["tiny"]["contact"] > 0
    assert found.as_dict()["status"] == "NOT_CALIBRATED"
    value = {
        item: found.value_minor("a", item, 100_000, needs_person=False) for item in (link, order)
    }
    assert value[order] > 0 > value[link]
    # A person's work is a cost, and an unknown group gets the average.
    assert found.value_minor("a", order, 100_000, needs_person=True) < value[order]
    assert found.value_minor("new", order, 100_000, needs_person=False) > 0
    with pytest.raises(ValueError, match="were not"):
        learn([Observation("a", link.key, 1, 0)])


def test_leaving_somebody_alone_is_a_real_choice() -> None:
    useless = learn(
        [Observation("a", NO_CONTACT, 1, 0)] * 50 + [Observation("a", OPTIONS[0].key, 0, 0)] * 50
    )
    purchases = build_commercial("m2-alone", 40)
    log, cases = run(ValueSelection(BASIC, table=useless), purchases)
    assert {entry["option"] for entry in log if entry["what"] == "decided"} == {NO_CONTACT}
    assert total(cases)["messages"] == 0


class Answers:
    def __init__(self, answer: Callable[[Packet], object]) -> None:
        self.answer, self.packets = answer, list[Packet]()

    async def propose(self, packet: Packet) -> object:
        self.packets.append(packet)
        return self.answer(packet)


def broken(_: Packet) -> object:
    raise TimeoutError


@pytest.mark.parametrize(
    ("answer", "result"),
    [
        (lambda packet: "send_everything_now", "discarded: not an allowed option"),
        (lambda packet: {"option": NO_CONTACT, "amount": 1}, "discarded: not an allowed option"),
        (lambda packet: None, "discarded: not an allowed option"),
        (broken, "failed: TimeoutError"),
    ],
)
def test_a_proposal_outside_the_list_changes_nothing(answer: Any, result: str) -> None:
    purchases, value = build_commercial("m2-slot", 40), small_tables()["today"]
    log, _ = run(StrategistSlot(TODAY, table=value, proposer=Answers(answer)), purchases)
    by_table, _ = run(ValueSelection(TODAY, table=value), purchases)
    assert {e["result"] for e in log if e["what"] == "strategist"} == {result}
    assert [entry for entry in log if entry["what"] != "strategist"] == by_table


def test_an_allowed_proposal_counts_but_the_gate_stays() -> None:
    purchases, value = build_commercial("m2-slot", 60), small_tables()["today"]
    proposer = Answers(lambda packet: Option(Route.PAYMENT_LINK, Hint.OTHER_METHOD).key)
    log, cases = run(StrategistSlot(TODAY, table=value, proposer=proposer), purchases)
    assert {e["route"] for e in log if e["what"] == "message_sent"} == {"payment_link"}
    assert total(cases)["approvals_asked"] > 0
    assert total(cases)["messages_without_permission"] == 0
    # Nothing in the packet leads to a person, an order or an exact amount.
    text = repr(proposer.packets)
    for item in purchases.purchases:
        visible = item.visible
        assert visible.reference not in text and visible.contact not in text
        assert visible.order_id not in text and str(visible.amount_minor) not in text


def test_without_a_proposer_there_is_no_result() -> None:
    log = asyncio.run(
        CommercialWorld(build_commercial("m2-slot", 20)).run(
            StrategistSlot(BASIC, table=small_tables()["basic"])
        )
    )
    errors = [entry["error"] for entry in log if entry["what"] == "approach_error"]
    assert errors and all("not built" in error for error in errors)
    assert STRATEGIST not in ARMS


def test_an_uncertain_cause_is_its_own_group() -> None:
    groups = {
        entry["group"]
        for entry in run(rules(), build_commercial("m2-groups", 200))[0]
        if entry["what"] == "decided"
    }
    assert {CauseStatus.UNCERTAIN.value, CauseStatus.CANNOT_BE_KNOWN.value} <= groups
    assert strategies.LEFT_CHECKOUT in groups
    assert callable(group_of)


# ---- assumptions, declaration and proof --------------------------------------------------------


def test_assumptions_can_be_changed_from_a_file_and_mistakes_are_refused(tmp_path: Path) -> None:
    file = tmp_path / "mine.json"
    file.write_text(json.dumps({"contact_allowed": 0.5, "causes": {"outage": {"other_method": 0}}}))
    mine = load(file)
    assert mine.contact_allowed == 0.5
    assert mine.causes[Cause.OUTAGE].other_method == 0
    assert mine.sha256 != DEFAULTS.sha256
    for wrong in (
        {"no_such_value": 1},
        {"contact_allowed": 1.5},
        {"fails": 0.9},
        {"person_reacts": -1},
        {"causes": {"outage": {"share": 0.9}}},
    ):
        with pytest.raises(ValueError):
            changed(wrong)
    for name, low, high in ranges():
        for value in (low, high):
            changed({name: value})


def test_a_larger_experiment_needs_the_owner() -> None:
    for wrong in (
        {"checkouts": 41},
        {"training": 601},
        {"seeds": ("a", "b", "c", "d")},
        {"training_seed": "m2-smoke-1"},
    ):
        with pytest.raises(ValueError):
            Plan(**wrong)  # type: ignore[arg-type]


def test_the_saved_numbers_follow_from_the_logs() -> None:
    plan = Plan(seeds=("m2-t1", "m2-t2"), checkouts=12, training=60, training_seed="m2-t3")
    declared = declaration(plan)
    result, logs = asyncio.run(smoke(plan))

    assert set(result["not_run"]) == {STRATEGIST, HISTORICAL}
    assert set(result["comparisons"]) == set(ARMS)
    assert result["comparisons"][NOTHING]["extra_net_minor"] == 0
    assert rebuild(declared, result, logs) == []
    sent = next(e for log in logs["rules_order_basic"] for e in log if e["what"] == "message_sent")
    sent["allowed"] = False
    assert rebuild(declared, result, logs)


def test_the_simulator_cannot_use_the_network() -> None:
    import httpx

    with no_network(), pytest.raises(RuntimeError, match="network"):
        httpx.Client().get("https://api.razorpay.com")


def test_the_measurement_plan_shows_these_assumptions() -> None:
    assert table() in (DOCS / "MEASUREMENT-PLAN.md").read_text(encoding="utf-8")
