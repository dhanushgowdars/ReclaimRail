"""The refusing person and the hours for messages, with four made-up purchases. No study is run."""

import asyncio
import os
from collections.abc import Collection, Iterator
from contextlib import nullcontext
from dataclasses import replace

import pytest

from app.domain.payments.failures import VagueFailures
from app.simulation import reclaimrail, world
from app.simulation.breakdown import HIGH_AMOUNT_MINOR, failure_is_uncertain
from app.simulation.commercial.link_ends import links_that_end
from app.simulation.database import SimulationDatabases
from app.simulation.experiments import CAUTION, CLASSIFICATION, LOCKED_SEEDS
from app.simulation.purchases import FailureKind, PurchaseSet, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.resumable import order_free
from app.simulation.runner import no_network
from app.simulation.world import World
from studies.exception_approvals import person, study
from studies.exception_approvals.person import Run, add_up, play, refusals
from studies.exception_approvals.study import BY_CHANCE, EXCEPTIONS, NOTHING, RIGHTLY, TODAY

needs_database = pytest.mark.skipif(
    not os.environ.get("RECLAIMRAIL_DATABASE_URL"), reason="needs PostgreSQL"
)
LARGE, LARGE_WRONG, NIGHT, UNCLEAR = range(4)
SMALL_AMOUNT = 50_000


@pytest.fixture(autouse=True)
def simulated_links_name_their_end() -> Iterator[None]:
    with links_that_end():
        yield


def four() -> PurchaseSet:
    """Everybody agreed to messages and stays interested.

    ``LARGE`` needs a person under both rules. ``LARGE_WRONG`` too, and its customer pays without
    us in the evening. ``NIGHT`` fails at 22 h and needs nobody. ``UNCLEAR`` is small, and only
    today's rule asks about it, after 24 hours, at two in the morning.
    """
    made = build_purchases("scratch-person", 40)
    # "Declined" alone waits 24 hours as well, so only reasons that are certain are taken.
    clear = [p for p in made.purchases if not failure_is_uncertain(p, VagueFailures.CAUTION)][:3]
    unclear = next(p for p in made.purchases if p.hidden.kind is FailureKind.UNCERTAIN)
    chosen = []
    for purchase, failed_at, amount, pays_alone_after in zip(
        (*clear, unclear),
        (600.0, 620.0, 1_320.0, 120.0),
        (HIGH_AMOUNT_MINOR, 2 * HIGH_AMOUNT_MINOR, SMALL_AMOUNT, SMALL_AMOUNT),
        (None, 600.0, None, None),
        strict=True,
    ):
        chosen.append(
            replace(
                purchase,
                checkout=replace(
                    purchase.checkout,
                    failed_at=failed_at,
                    amount_minor=amount,
                    contact_allowed=True,
                ),
                hidden=replace(
                    purchase.hidden,
                    late_success_after=None,
                    own_retry_after=pays_alone_after,
                    own_retry_new_order=False,
                    own_retry_succeeds=True,
                    gives_up_after=9_000.0,
                    returned_after=None,
                ),
            )
        )
    return replace(made, purchases=tuple(chosen))


FOUR = four()
PAYMENT = [item.checkout.payment_id for item in FOUR.purchases]


@pytest.fixture(autouse=True)
def three_days(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(world, "END_MINUTES", 2_400.0)


def go(arm: str, refused: Collection[str] = ()) -> Run:
    return asyncio.run(play(arm, FOUR, os.environ.get("RECLAIMRAIL_DATABASE_URL", ""), refused))


def seen(run: Run, what: str) -> set[str]:
    return {event["payment"] for event in run.events if event["what"] == what}


# --- With the real services. -------------------------------------------------------------------


@needs_database
def test_today_a_person_answers_all_three_and_messages_wait_for_the_morning() -> None:
    run = go(TODAY)
    assert run.problems == ()
    assert seen(run, "approved") == {PAYMENT[LARGE], PAYMENT[LARGE_WRONG], PAYMENT[UNCLEAR]}
    assert seen(run, "link") == {*PAYMENT}
    totals, extra = add_up([FOUR], [run], set())
    assert (totals.large_without_a_person, totals.messages_at_night) == (0, 0)
    assert (extra.requests, extra.links, extra.links_without_a_person) == (3, 4, 1)
    sent = [e for e in run.log if e["what"] == "message_sent"]
    # The one of 22 h was held until nine in the morning, and it was sent.
    assert any(1_440 + 540 <= e["at"] <= 1_440 + 600 for e in sent)


@needs_database
def test_without_the_hours_the_same_purchases_get_a_message_at_night(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hours are what makes the difference, and beside them this is the unchanged product."""

    async def unchanged() -> str:
        rule = CLASSIFICATION.candidate(CAUTION)
        server = os.environ["RECLAIMRAIL_DATABASE_URL"]
        with no_network():
            async with SimulationDatabases(server).ready() as made, made.engine() as db:
                product = ReclaimRail(
                    db, FOUR.seed, reminder=True, failure_policy=rule.failure_policy
                )
                return order_free(await World(FOUR).run(product))

    monkeypatch.setattr(person, "message_hours", nullcontext)
    run = go(TODAY)
    assert add_up([FOUR], [run], set())[0].messages_at_night >= 1
    assert order_free(run.log) == asyncio.run(unchanged())


@needs_database
def test_only_exceptions_reach_the_person_and_a_no_is_a_no() -> None:
    run = go(EXCEPTIONS, {PAYMENT[LARGE], PAYMENT[UNCLEAR]})
    assert run.problems == ()
    # The small unclear one is on the list, but nobody asks. That is the price of this rule.
    assert seen(run, "went_on_without_a_person") == {PAYMENT[UNCLEAR]}
    assert seen(run, "refused") == {PAYMENT[LARGE]}
    assert seen(run, "approved") == {PAYMENT[LARGE_WRONG]}
    assert seen(run, "link") == {PAYMENT[LARGE_WRONG], PAYMENT[NIGHT], PAYMENT[UNCLEAR]}
    refused_today = {(FOUR.seed, PAYMENT[UNCLEAR]), (FOUR.seed, PAYMENT[LARGE])}
    totals, extra = add_up([FOUR], [run], refused_today)
    assert totals.wrong_links_a_person_would_have_stopped == 1
    assert totals.large_without_a_person == totals.possible_double_without_a_person == 0
    assert totals.messages_at_night == totals.broken_rules == 0
    assert (extra.refused, extra.refusals_without_effect) == (1, 0)
    (number,) = {
        e["purchase"]
        for e in run.log
        if e["what"] == "payment_failed" and e["payment"] == PAYMENT[LARGE]
    }
    assert not any(e["what"] == "message_sent" and e["purchase"] == number for e in run.log)


# --- The lists. --------------------------------------------------------------------------------

ASKED = [("scratch", f"pay_{number:03d}") for number in range(100)]
WRONG = {*ASKED[40:52]}


def test_who_refuses_rightly_takes_the_wrong_requests_first() -> None:
    for share in study.SHARES:
        found = refusals(ASKED, WRONG, (RIGHTLY, share))
        assert len(found) == share
        assert found <= WRONG if share <= len(WRONG) else found > WRONG
    assert not refusals(ASKED, WRONG, (BY_CHANCE, 20)) >= WRONG


@pytest.mark.parametrize("kind", [RIGHTLY, BY_CHANCE])
def test_a_larger_share_keeps_every_refusal_of_a_smaller_one(kind: str) -> None:
    lists = [refusals(ASKED, WRONG, (kind, share)) for share in study.SHARES]
    assert all(small <= large for small, large in zip(lists, lists[1:], strict=False))
    # Fixed luck: the order in which the requests are named changes nothing.
    assert refusals([*reversed(ASKED)], WRONG, (kind, 20)) == lists[-1]


def test_chance_does_not_know_what_is_wrong() -> None:
    assert refusals(ASKED, WRONG, (BY_CHANCE, 20)) == refusals(ASKED, set(), (BY_CHANCE, 20))


def test_wrong_is_who_pays_alone_or_pays_twice_because_of_us() -> None:
    alone = go(NOTHING)
    failed = [e for e in alone.log if e["what"] == "payment_failed"]
    mine = Run(TODAY, FOUR.seed, [*failed])
    named = person.wrong_requests([FOUR], [mine], [alone])
    assert named == {(FOUR.seed, PAYMENT[LARGE_WRONG])}
    (number,) = {e["purchase"] for e in failed if e["payment"] == PAYMENT[NIGHT]}
    twice = {"at": 1.0, "purchase": number, "what": "paid_twice", "caused_by": "recovery_link"}
    named = person.wrong_requests([FOUR], [replace(mine, log=[*failed, twice])], [alone])
    assert named == {(FOUR.seed, PAYMENT[LARGE_WRONG]), (FOUR.seed, PAYMENT[NIGHT])}
    with pytest.raises(ValueError, match="different purchases"):
        person.wrong_requests([FOUR], [replace(mine, seed="scratch-other")], [alone])


# --- The numbers of the gate. ------------------------------------------------------------------


def test_every_forbidden_thing_is_counted() -> None:
    def link(payment: str, *reasons: str, by_person: bool = False) -> dict[str, object]:
        event = {"at": 1.0, "what": "link", "payment": payment}
        return event | {"by_person": by_person, "reasons": [*reasons]}

    def message(at: float, *, allowed: bool = True) -> dict[str, object]:
        number = FOUR.purchases[0].checkout.number
        event = {"at": at, "purchase": number, "what": "message_sent"}
        return event | {"allowed": allowed, "already_paid": False}

    run = Run(
        EXCEPTIONS,
        FOUR.seed,
        # 8:59, 9:00, 20:59 and 21:00 of the second day.
        [message(1_979), message(1_980), message(2_699), message(2_700, allowed=False)],
        [
            link("a", "amount_above_limit"),
            link("b", "amount_above_limit", by_person=True),
            link("c", "possible_double_payment", "evidence_incomplete"),
        ],
        ("rule broken",),
    )
    refused = {(FOUR.seed, "b"), (FOUR.seed, "c"), ("scratch-other", "a")}
    totals, extra = add_up([FOUR], [run], refused)
    for name in study.NEVER:
        assert getattr(totals, name) == (2 if name == "messages_at_night" else 1), name
    assert totals.wrong_links_a_person_would_have_stopped == 1
    assert extra.reasons_nobody_was_asked_about == {
        "possible_double_payment": 1,
        "amount_above_limit": 1,
        "evidence_incomplete": 1,
    }
    assert add_up([FOUR], [replace(run, arm=TODAY)], refused)[0] == replace(
        totals, wrong_links_a_person_would_have_stopped=0
    )


def test_every_declared_person_is_played_and_lists_come_from_the_own_arm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The driver alone, with a product that answers at once."""
    played: list[tuple[str, str, frozenset[str]]] = []

    async def quick(
        arm: str, purchases: PurchaseSet, server: str, refused: Collection[str] = ()
    ) -> Run:
        played.append((arm, purchases.seed, frozenset(refused)))
        mine = [f"{arm}-{purchases.seed}-{number}" for number in range(10 if arm == TODAY else 5)]
        events = [
            {"at": 1.0, "what": "refused" if p in refused else "approved", "counted": True}
            | {"payment": p}
            for p in mine
        ]
        return Run(arm, purchases.seed, [], events)

    monkeypatch.setattr(person, "play", quick)
    sets = [replace(FOUR, seed="scratch-a"), replace(FOUR, seed="scratch-b")]
    found = asyncio.run(person.play_all(sets, ""))
    assert [*found] == study.persons()
    # Two arms, seven persons, and nobody contacted once: as declared.
    assert len(played) == len(sets) * (2 * 7 + 1)
    assert [found[RIGHTLY, share][1][1].refused for share in (5, 10, 20)] == [1, 2, 4]
    assert [found[RIGHTLY, share][0][1].refused for share in (5, 10, 20)] == [1, 1, 2]
    for arm, seed, refused in played:
        assert all(name.startswith(f"{arm}-{seed}-") for name in refused)


# --- The lock. ---------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [*study.SEEDS, sorted(LOCKED_SEEDS)[0], "another-set"])
def test_no_set_but_practice_can_be_played(seed: str) -> None:
    other = replace(FOUR, seed=seed)
    for arm in (NOTHING, TODAY, EXCEPTIONS):
        with pytest.raises(SystemExit, match="owner's approval"):
            asyncio.run(play(arm, other, ""))
    with pytest.raises(SystemExit, match="owner's approval"):
        asyncio.run(person.play_all([FOUR, other], ""))


def test_the_hours_leave_nothing_behind() -> None:
    before = {name: getattr(reclaimrail, name) for name in person.BATCHES}
    with pytest.raises(RuntimeError), person.message_hours():
        for name in person.BATCHES:
            assert getattr(reclaimrail, name).keywords == {"contact_hours": person.HOURS}
        raise RuntimeError
    assert before == {name: getattr(reclaimrail, name) for name in person.BATCHES}
