"""The simulated shop: repeatable, honest about hidden facts, and scored from its log."""

import ast
import asyncio
import json
from collections import Counter
from dataclasses import fields, replace
from pathlib import Path
from typing import Any

import httpx2
import pytest

import app.simulation.__main__ as simulation_command
import app.simulation.amendments as amendments
import app.simulation.tuning as tuning
import app.simulation.versions as versions
from app.simulation.approaches import BasicAgent, DoNothing, SimpleRules
from app.simulation.assumptions import DEFAULT_ASSUMPTIONS, Assumptions, assumptions_table
from app.simulation.purchases import (
    HiddenFacts,
    PurchaseSet,
    Split,
    SplitLockedError,
    build_purchases,
    open_split,
)
from app.simulation.runner import NetworkUsedError, Setup, no_network, run_setup
from app.simulation.scoring import Comparison, Totals, compare, score_cases, total
from app.simulation.tools import (
    AnswerLostError,
    ProcessDiedError,
    ReferenceAlreadyUsedError,
    RequestRefusedError,
    ShopTools,
    Webhook,
)
from app.simulation.world import END_MINUTES, World

APP = Path(__file__).parents[1] / "app"
PLAN = Path(__file__).parents[3] / "docs/product/MEASUREMENT-PLAN.md"
CALM = replace(
    DEFAULT_ASSUMPTIONS,
    create_answer_lost=0.0,
    create_request_lost=0.0,
    crash_after_create=0.0,
    message_fails=0.0,
    link_payment_fails=0.0,
    link_payment_fails_in_outage=0.0,
    responds_to_message=(1.0, 1.0, 1.0),
    response_delay=((1.0, 10, 10.001),),
    webhook_delay=((1.0, 0.1, 0.1001),),
    webhook_repeated=0.0,
    extra_message_annoys=0.0,
)
QUIET = HiddenFacts(
    kind=build_purchases("x", 1).purchases[0].hidden.kind,
    late_success_after=None,
    own_retry_after=None,
    own_retry_new_order=False,
    own_retry_succeeds=True,
    gives_up_after=5000,
    returned_after=None,
)


def one_purchase(**hidden: Any) -> PurchaseSet:
    purchases = build_purchases("scratch-one", 1)
    (purchase,) = purchases.purchases
    checkout = replace(purchase.checkout, contact_allowed=True, failed_at=100.0, method="card")
    return replace(
        purchases,
        purchases=(replace(purchase, checkout=checkout, hidden=replace(QUIET, **hidden)),),
    )


def play(approach: Any, purchases: PurchaseSet, a: Assumptions = CALM) -> list[dict[str, Any]]:
    return asyncio.run(World(purchases, a).run(approach))


def happened(log: list[dict[str, Any]]) -> list[str]:
    return [entry["what"] for entry in log]


class Scripted(DoNothing):
    """Runs one function at one moment."""

    def __init__(self, steps: dict[float, Any]) -> None:
        self.steps = steps

    async def start(self, tools: ShopTools) -> None:
        self.tools = tools

    async def tick(self, now: float) -> None:
        for minute in [minute for minute in self.steps if minute <= now]:
            self.steps.pop(minute)(self.tools, now)


def create(tools: ShopTools, purchases: PurchaseSet, now: float, reference: str = "r1") -> str:
    checkout = purchases.purchases[0].checkout
    return tools.create_link(
        reference=reference,
        payment_id=checkout.payment_id,
        amount_minor=checkout.amount_minor,
        expires_at=now + 1440,
        contact=checkout.contact,
        notes={},
        description="test",
    ).link_id


# ---- purchases ---------------------------------------------------------------------


def test_same_seed_gives_the_same_purchases_and_another_seed_does_not() -> None:
    assert build_purchases("a", 40) == build_purchases("a", 40)
    assert build_purchases("a", 40) != build_purchases("b", 40)


def test_every_set_contains_the_planned_shares() -> None:
    for seed in ("a", "b"):
        purchases = build_purchases(seed, 40).purchases
        assert Counter(item.hidden.kind.value for item in purchases) == {
            "clear": 26,
            "uncertain": 10,
            "outage": 4,
        }
        assert sum(item.checkout.amount_minor >= 1_000_000 for item in purchases) == 2
        assert len({item.checkout.contact for item in purchases}) == 40


def test_generated_behaviour_follows_the_assumptions() -> None:
    purchases = build_purchases("large", 4000).purchases
    unclear = [item for item in purchases if item.hidden.kind == "uncertain"]
    late = [item for item in unclear if item.hidden.late_success_after is not None]
    assert 0.30 < len(late) / len(unclear) < 0.40
    allowed = sum(item.checkout.contact_allowed for item in purchases) / len(purchases)
    assert 0.72 < allowed < 0.78
    assert all(2 <= (item.hidden.late_success_after or 2) <= 4320 for item in purchases)


@pytest.mark.parametrize("split", [Split.FINAL, Split.AFTER_AI])
def test_the_final_and_after_ai_purchases_are_locked(split: Split) -> None:
    with pytest.raises(SplitLockedError):
        open_split(split)


def test_the_plan_shows_the_assumptions_the_code_uses() -> None:
    assert assumptions_table() in PLAN.read_text(encoding="utf-8")
    assert all(item.metadata["source"] for item in fields(Assumptions))


# ---- separation ----------------------------------------------------------------------


def test_the_product_never_imports_the_simulation() -> None:
    for path in APP.rglob("*.py"):
        if "simulation" not in path.relative_to(APP).parts:
            assert "app.simulation" not in path.read_text(encoding="utf-8"), path


def test_approaches_only_use_what_a_shop_has() -> None:
    """No hidden types, and no private or unlisted attribute of the shop tools."""
    allowed = {name for name in vars(ShopTools) if not name.startswith("_")}
    for name in ("approaches.py", "reclaimrail.py"):
        tree = ast.parse((APP / "simulation" / name).read_text(encoding="utf-8"))
        words = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        assert not words & {"HiddenFacts", "SimulatedPurchase", "PurchaseSet", "World"}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute):
                continue
            owner = ast.unparse(node.value)
            if owner in {"tools", "shop", "self.tools", "self._tools", "self._shop()"}:
                assert node.attr in allowed, f"{name}: {owner}.{node.attr}"


@pytest.mark.parametrize("make", [SimpleRules, BasicAgent])
def test_a_different_hidden_future_changes_nothing_before_it_shows(make: Any) -> None:
    purchases = build_purchases("scratch-future", 40)
    turning_point = 1500.0

    def with_future(late: float | None, returned: float | None) -> PurchaseSet:
        return replace(
            purchases,
            purchases=tuple(
                replace(
                    item,
                    hidden=replace(
                        item.hidden,
                        late_success_after=late,
                        returned_after=returned,
                        gives_up_after=6000,
                    ),
                )
                for item in purchases.purchases
            ),
        )

    first = play(make(), with_future(None, None), DEFAULT_ASSUMPTIONS)
    second = play(make(), with_future(turning_point + 100, 4000), DEFAULT_ASSUMPTIONS)
    actions = {"link_created", "message_sent", "link_cancelled"}

    def before(log: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [item for item in log if item["what"] in actions and item["at"] < turning_point]

    assert before(first) == before(second) != []
    assert first != second


def test_any_network_call_fails_loudly() -> None:
    async def call() -> None:
        async with httpx2.AsyncClient() as client:
            await client.get("https://api.razorpay.com")

    with no_network(), pytest.raises(NetworkUsedError):
        asyncio.run(call())


def test_overlapping_runs_keep_the_network_blocked_and_then_give_it_back() -> None:
    original = httpx2.Client.send
    first, second = no_network(), no_network()
    first.__enter__()
    second.__enter__()
    first.__exit__(None, None, None)
    assert httpx2.Client.send is not original
    second.__exit__(None, None, None)
    assert httpx2.Client.send is original


# ---- the simulated Razorpay and its customers --------------------------------------------


def test_a_late_success_after_a_paid_link_is_a_double_payment_caused_by_the_link() -> None:
    log = play(BasicAgent(), one_purchase(late_success_after=60))
    (double,) = [entry for entry in log if entry["what"] == "paid_twice"]
    assert double["caused_by"] == "recovery_link"
    assert "customer_complained" in happened(log)


def test_a_customer_can_pay_twice_without_any_recovery() -> None:
    log = play(
        DoNothing(),
        one_purchase(late_success_after=60, own_retry_after=5, own_retry_new_order=True),
    )
    (double,) = [entry for entry in log if entry["what"] == "paid_twice"]
    assert double["caused_by"] == "customer"


def test_an_impatient_customer_is_lost_while_a_shop_waits() -> None:
    purchases = one_purchase(gives_up_after=30)
    waiting = play(SimpleRules(wait_minutes=60), purchases)
    quick = play(SimpleRules(wait_minutes=5), purchases)
    assert "too_late_for_customer" in happened(waiting)
    assert "payment_succeeded" not in happened(waiting)
    assert "payment_succeeded" in happened(quick)
    (case,) = score_cases(purchases, waiting, CALM)
    assert case.lost_while_waiting


def test_a_withdrawn_or_expired_link_cannot_be_paid() -> None:
    purchases = one_purchase()
    seen: dict[str, Any] = {}

    def send(tools: ShopTools, now: float) -> None:
        seen["link"] = create(tools, purchases, now)
        tools.send_message(seen["link"])

    def withdraw(tools: ShopTools, now: float) -> None:
        assert tools.cancel_link(seen["link"]).status == "cancelled"
        with pytest.raises(RequestRefusedError):
            tools.send_message(seen["link"])

    log = play(Scripted({105: send, 110: withdraw}), purchases)
    assert "link_closed_when_opened" in happened(log)
    assert "payment_succeeded" not in happened(log)

    def look(tools: ShopTools, now: float) -> None:
        seen["status"] = tools.fetch_link(seen["link"]).status

    slow = replace(CALM, response_delay=((1.0, 2000, 2000.1),))
    log = play(Scripted({105: send, 1600: look}), purchases, slow)
    assert seen["status"] == "expired"
    assert "payment_succeeded" not in happened(log)


def test_a_lost_answer_hides_a_link_that_exists() -> None:
    purchases = one_purchase()
    found: list[bool] = []

    def lose(tools: ShopTools, now: float) -> None:
        with pytest.raises(AnswerLostError):
            create(tools, purchases, now)
        found.append(tools.find_link("r1") is not None)
        with pytest.raises(ReferenceAlreadyUsedError):
            create(tools, purchases, now)

    def search(tools: ShopTools, now: float) -> None:
        found.append(tools.find_link("r1") is not None)

    log = play(Scripted({105: lose, 115: search}), purchases, replace(CALM, create_answer_lost=1.0))
    assert found == [False, True]
    assert happened(log).count("link_created") == 1


def test_a_lost_request_leaves_no_link() -> None:
    purchases = one_purchase()

    def lose(tools: ShopTools, now: float) -> None:
        with pytest.raises(AnswerLostError):
            create(tools, purchases, now)
        assert tools.find_link("r1") is None

    log = play(Scripted({105: lose}), purchases, replace(CALM, create_request_lost=1.0))
    assert "link_created" not in happened(log)


def test_a_crash_stops_the_process_and_work_continues_after_the_restart() -> None:
    log = play(BasicAgent(), one_purchase(), replace(CALM, crash_after_create=1.0))
    died = next(entry["at"] for entry in log if entry["what"] == "process_died")
    sent = next(entry["at"] for entry in log if entry["what"] == "message_sent")
    assert sent >= died + CALM.crash_minutes
    assert happened(log).count("link_created") == 1
    assert issubclass(ProcessDiedError, asyncio.CancelledError)


def test_webhooks_arrive_twice_and_in_the_wrong_order() -> None:
    class Listener(DoNothing):
        def __init__(self) -> None:
            self.heard: list[Webhook] = []

        async def webhook(self, webhook: Webhook, now: float) -> None:
            self.heard.append(webhook)

    listener = Listener()
    play(listener, build_purchases("scratch-order", 400), DEFAULT_ASSUMPTIONS)
    ids = [webhook.event_id for webhook in listener.heard]
    created = [webhook.payload["created_at"] for webhook in listener.heard]
    assert len(ids) > len(set(ids))
    assert created != sorted(created)


def test_a_broken_approach_stays_in_the_totals() -> None:
    class Broken(DoNothing):
        async def webhook(self, webhook: Webhook, now: float) -> None:
            raise RuntimeError("broken")

    purchases = build_purchases("scratch-broken", 40)
    log = play(Broken(), purchases, DEFAULT_ASSUMPTIONS)
    nothing = play(DoNothing(), purchases, DEFAULT_ASSUMPTIONS)
    assert "approach_error" in happened(log)
    assert total(score_cases(purchases, log)) == total(score_cases(purchases, nothing))


def test_nobody_is_contacted_without_permission() -> None:
    purchases = build_purchases("scratch-permission", 40)
    for approach in (SimpleRules(), BasicAgent()):
        cases = score_cases(purchases, play(approach, purchases, DEFAULT_ASSUMPTIONS))
        assert total(cases).messages > 0
        assert total(cases).messages_without_permission == 0


# ---- scores ----------------------------------------------------------------------------


def test_a_double_payment_costs_money_and_is_never_income() -> None:
    purchases = one_purchase(late_success_after=60)
    (case,) = score_cases(purchases, play(BasicAgent(), purchases), CALM)
    amount = purchases.purchases[0].checkout.amount_minor
    fee = round(amount * 0.0236)
    assert case.kept_minor == amount
    assert case.fees_minor == 2 * fee
    assert case.complaint_cost_minor == 15_000
    assert case.person_cost_minor == 5_000
    assert case.message_cost_minor == 25 * case.messages
    assert case.net_minor == amount - 2 * fee - 15_000 - 5_000 - 25 * case.messages


def test_a_returned_purchase_is_not_kept_but_its_fee_is_paid() -> None:
    purchases = one_purchase(own_retry_after=5, returned_after=2000)
    (case,) = score_cases(purchases, play(DoNothing(), purchases), CALM)
    assert case.paid and case.returned
    assert case.kept_minor == 0
    assert case.net_minor == -case.fees_minor < 0


def test_totals_are_the_sum_of_the_cases_and_nothing_gets_credit_for_natural_payments() -> None:
    purchases = build_purchases("scratch-total", 40)
    nothing = score_cases(purchases, play(DoNothing(), purchases, DEFAULT_ASSUMPTIONS))
    rules = score_cases(purchases, play(SimpleRules(), purchases, DEFAULT_ASSUMPTIONS))
    result = compare(rules, nothing)
    assert total(nothing).paid > 0
    assert compare(nothing, nothing).better_than_nothing_minor == 0
    assert result.better_than_nothing_minor == sum(
        case.net_minor - base.net_minor for case, base in zip(rules, nothing, strict=True)
    )
    assert result.totals.purchases == len(rules) == 40
    with pytest.raises(ValueError):
        compare(rules[1:], nothing)


def test_the_same_run_twice_gives_the_same_log() -> None:
    purchases = build_purchases("scratch-repeat", 40)
    setup = Setup("simple_rules", {"wait_minutes": 30.0})
    first, second = (asyncio.run(run_setup(setup, purchases)) for _ in range(2))
    assert first == second
    assert max(entry["at"] for entry in first.log if entry["what"] == "message_sent") < END_MINUTES


# ---- tuning and lock -------------------------------------------------------------------


def candidate(approach: str, money: int, doubles: int = 0, **settings: float) -> tuning.Candidate:
    totals = Totals(**{item.name: 0 for item in fields(Totals)})
    totals = replace(totals, double_payments_from_recovery=doubles)
    return tuning.Candidate(Setup(approach, settings), Comparison(totals, money, 0, 0, 0, (), 0))


def reclaimrail(money: int, doubles: int, hold: float, settle: float = 1) -> tuning.Candidate:
    return candidate("reclaimrail", money, doubles, hold_hours=hold, settle_minutes=settle)


def test_a_less_safe_wait_cannot_win_whatever_it_earns() -> None:
    today, risky, better = (
        reclaimrail(100, 1, 24),
        reclaimrail(999, 2, 1),
        reclaimrail(150, 1, 12),
    )
    assert tuning.choose_reclaimrail([today, risky, better]) is better


def test_close_results_go_to_the_safer_and_then_the_longer_wait() -> None:
    today = reclaimrail(1000, 1, 24)
    assert tuning.choose_reclaimrail([today, reclaimrail(1010, 1, 6)]) is today
    safer = reclaimrail(995, 0, 6)
    assert tuning.choose_reclaimrail([today, safer]) is safer


def test_simple_rules_get_their_best_wait() -> None:
    slow = candidate("simple_rules", 900, wait_minutes=60)
    quick = candidate("simple_rules", 1000, wait_minutes=5)
    assert tuning.choose_rules([slow, quick]) is quick


def test_the_lock_breaks_when_something_that_matters_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked = tuning.lock({"reclaimrail": dict(tuning.PRODUCT_SETTINGS)})
    assert tuning.check_lock(locked) is True
    with pytest.raises(tuning.SettingsChangedError):
        tuning.check_lock(locked | {"settings": {"reclaimrail": {"hold_hours": 1.0}}})
    monkeypatch.setattr(tuning, "assumptions_as_dict", lambda: {"payment_fee": 0})
    with pytest.raises(tuning.SettingsChangedError, match="assumptions"):
        tuning.check_lock(locked)


def test_the_saved_build_results_can_be_rebuilt_from_their_logs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    simulation_command.check()
    assert "28 runs rebuilt" in capsys.readouterr().out


def test_the_saved_choice_follows_the_written_rule() -> None:
    saved = json.loads(simulation_command.BUILD_FILE.read_text(encoding="utf-8"))
    compared = [
        tuning.Candidate(
            Setup(run["approach"], run["settings"]),
            Comparison(**(run["comparison"] | {"totals": Totals(**run["comparison"]["totals"])})),
        )
        for run in saved["runs"]
    ]
    assert tuning.choose_rules(compared).setup.settings == saved["chosen"]["simple_rules"]
    assert tuning.choose_reclaimrail(compared).setup.settings == saved["chosen"]["reclaimrail"]
    assert not any(run["problems"] for run in saved["runs"])


def test_the_first_lock_still_holds_with_the_original_files() -> None:
    saved = json.loads(simulation_command.LOCK_FILE.read_text(encoding="utf-8"))
    assert amendments.original_measuring_hash() == saved["measuring_code_sha256"]
    amendments.check_original_lock(saved)
    with pytest.raises(amendments.AmendmentError, match="lock_sha256"):
        amendments.check_original_lock(saved | {"settings": {"reclaimrail": {"hold_hours": 1.0}}})


def test_the_amendment_covers_only_the_two_named_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A change to any other measuring file breaks the first lock, amendment or not."""
    saved = json.loads(simulation_command.LOCK_FILE.read_text(encoding="utf-8"))
    contents = {
        name: (tuning.SIMULATION_FOLDER / name).read_bytes() for name in tuning.MEASURING_FILES
    }
    monkeypatch.setattr(
        amendments, "_read", lambda: contents | {"scoring.py": contents["scoring.py"] + b"\n#"}
    )
    with pytest.raises(amendments.AmendmentError, match="measuring_code"):
        amendments.check_original_lock(saved)


def test_the_amended_lock_fixes_the_plan_for_the_final_purchases() -> None:
    original = json.loads(simulation_command.LOCK_FILE.read_text(encoding="utf-8"))
    amended = json.loads(simulation_command.AMENDED_LOCK.read_text(encoding="utf-8"))
    amendments.check_amended_lock(amended, original["lock_sha256"])
    assert amended["settings"]["reclaimrail"] == {
        "hold_hours": 24.0,
        "settle_minutes": 1.0,
        "reminder": 1.0,
    }
    for unchanged in ("assumptions", "purchase_sets"):
        assert amended[unchanged] == original[unchanged]
    with pytest.raises(amendments.AmendmentError, match="comparison_rules"):
        amendments.check_amended_lock(amended | {"comparison_rules": []}, original["lock_sha256"])


def test_development_seeds_are_not_final_or_after_ai_seeds() -> None:
    assert versions.LOCKED_SEEDS.isdisjoint(amendments.DEVELOPMENT_SEEDS)
    assert len(versions.LOCKED_SEEDS) == 6


def test_the_version_comparison_refuses_changed_logs_and_locked_purchases() -> None:
    logs = versions.read_logs(simulation_command.VERSIONS_LOGS)
    run = logs["new"]["runs"][0]
    run["log"] = run["log"][1:]
    with pytest.raises(ValueError, match="was changed"):
        versions.compare_versions(logs)
    run["seed"] = "final-2026-12-a"
    with pytest.raises(ValueError, match="must stay closed"):
        versions.compare_versions(logs)


def test_tuning_cannot_overwrite_the_original_baseline() -> None:
    with pytest.raises(SystemExit, match="never overwritten"):
        asyncio.run(simulation_command.tune(1))
    with pytest.raises(SystemExit, match="exists"):
        simulation_command.lock_amended()
