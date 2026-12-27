"""Control group, finished outcomes and extra money: M9, AR-11, DEC-202, DEC-203, DEC-205."""

import ast
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.domain.experiments import assignment as assignment_module
from app.domain.experiments.assignment import (
    ControlSettings,
    Group,
    assign,
)
from app.domain.experiments.draws import ONE, draw_below
from app.domain.experiments.estimate import Finding, amount_band, estimate
from app.domain.experiments.outcomes import (
    AssignedPurchase,
    Capture,
    PurchaseMoney,
    Result,
    Return,
    finish,
    next_version,
    outcome_of,
)
from app.domain.experiments.ranges import (
    Part,
    Size,
    difference,
    purchases_needed,
    smallest_visible_rise,
    wilson,
)
from app.domain.experiments.through_us import RouteCredit, paid_through_us

DOMAIN = Path(assignment_module.__file__).parents[1]
NOW = datetime(2026, 12, 1, 10, tzinfo=UTC)
SECRET = "a-secret-only-for-these-tests-123456"
PRICE = 50_000


def settings(ppm: int = 100_000, generation: int = 1) -> ControlSettings:
    return ControlSettings("shop", ppm, generation)


def assigned(purchase: str = "p-1", ppm: int = 100_000, generation: int = 1):
    return assign(settings(ppm, generation), purchase_id=purchase, secret=SECRET, now=NOW)


def at(days: float) -> datetime:
    return NOW + timedelta(days=days)


def money(*moves: tuple[str, float, int], known: bool = True) -> PurchaseMoney:
    """("a", 1, 500): payment a after a day. ("-a", 2, 500): given back after two days."""
    return PurchaseMoney(
        "p-1",
        PRICE,
        "INR",
        tuple(Capture(n, amount, at(d)) for n, d, amount in moves if n[0] != "-"),
        tuple(
            Return(f"r{i}", n[1:], amount, at(d))
            for i, (n, d, amount) in enumerate(moves)
            if n[0] == "-"
        ),
        known,
    )


def seen(records: PurchaseMoney | None, day: float = 8):
    return outcome_of(assigned(), records, read_at=at(day), price_minor=PRICE, currency="INR")


# ---- the draw -----------------------------------------------------------------------------------


def test_the_same_purchase_is_always_in_the_same_group() -> None:
    assert assigned("p-7") == assigned("p-7")
    later = assign(settings(), purchase_id="p-7", secret=SECRET, now=at(3))
    assert (later.group, later.draw) == (assigned("p-7").group, assigned("p-7").draw)


def test_names_secret_and_purpose_all_change_the_draw() -> None:
    def draw(*names: str, secret: str = SECRET, purpose: str = "x") -> int:
        return draw_below(2**60, secret=secret, purpose=purpose, names=names)

    found = {
        draw("a", "bc"),
        draw("ab", "c"),
        draw("abc"),
        draw("a", "bc", secret=SECRET + "!"),
        draw("a", "bc", purpose="y"),
    }
    assert len(found) == 5


@pytest.mark.parametrize("ppm", (0, 1, 100_000, 500_000))
def test_the_group_and_its_probability_follow_from_the_share(ppm: int) -> None:
    groups = [assigned(f"p-{n}", ppm) for n in range(4000)]
    assert all((a.group is Group.CONTROL) == (a.draw < ppm) for a in groups)
    assert {a.group_ppm for a in groups} <= {ppm, ONE - ppm}
    alone = sum(a.group is Group.CONTROL for a in groups)
    # Five standard errors.
    share = ppm / ONE
    assert abs(alone - 4000 * share) <= 5 * (4000 * share * (1 - share)) ** 0.5 + 1


@pytest.mark.parametrize(
    "wrong",
    (
        lambda: settings(500_001),
        lambda: settings(-1),
        lambda: settings(0.1),  # type: ignore[arg-type]
        lambda: settings(True),
        lambda: settings(generation=0),
        lambda: ControlSettings(""),
        lambda: replace(assigned(), group=Group.CONTROL, draw=999_999),
        lambda: replace(assigned(), assigned_at=datetime(2026, 1, 1)),
        lambda: assign(settings(), purchase_id="p", secret="short", now=NOW),
        lambda: assign(settings(), purchase_id="", secret=SECRET, now=NOW),
    ),
)
def test_wrong_settings_are_refused(wrong) -> None:
    with pytest.raises(ValueError):
        wrong()


def test_a_shop_starts_without_a_control_group() -> None:
    assert ControlSettings("shop").control_ppm == 0


# ---- outcomes -----------------------------------------------------------------------------------


def test_nobody_is_counted_before_the_waiting_time_is_over() -> None:
    paid = money(("a", 0.1, PRICE))
    assert seen(paid, 7.99) is None and seen(money(), 7.99) is None
    assert seen(paid).result is Result.PAID and seen(money()).result is Result.NOT_PAID


@pytest.mark.parametrize(
    ("records", "result", "kept"),
    (
        (money(), Result.NOT_PAID, 0),
        (money(("a", 7, PRICE)), Result.PAID, PRICE),
        (money(("a", 7.01, PRICE)), Result.NOT_PAID, 0),
        # Before the assignment, known only later. Nobody is left out.
        (money(("a", -0.1, PRICE)), Result.PAID, PRICE),
        (money(("a", 1, PRICE), ("-a", 2, PRICE)), Result.RETURNED, 0),
        (money(("a", 1, PRICE), ("-a", 2, 20_000)), Result.PAID, 30_000),
        # Twice paid: giving one back is no refund of the sale, whichever one it is.
        (money(("a", 1, PRICE), ("b", 1.1, PRICE)), Result.PAID, PRICE),
        (money(("a", 1, PRICE), ("b", 1.1, PRICE), ("-b", 2, PRICE)), Result.PAID, PRICE),
        (money(("a", 1, PRICE), ("b", 7.5, PRICE), ("-a", 7.9, PRICE)), Result.PAID, PRICE),
        (
            money(("a", 1, PRICE), ("b", 1.1, PRICE), ("-a", 2, PRICE), ("-b", 3, PRICE)),
            Result.RETURNED,
            0,
        ),
        # Given back and bought again: in time it counts, later it does not.
        (money(("a", 1, PRICE), ("-a", 2, PRICE), ("b", 3, PRICE)), Result.PAID, PRICE),
        (money(("a", 1, PRICE), ("-a", 2, PRICE), ("b", 7.5, PRICE)), Result.RETURNED, 0),
        # A return that comes later is not known yet.
        (money(("a", 1, PRICE), ("-a", 20, PRICE)), Result.PAID, PRICE),
        (money(known=False), Result.UNKNOWN, 0),
        (money(("a", 1, PRICE), known=False), Result.PAID, PRICE),
        (money(("a", 1, PRICE), ("-a", 2, PRICE), known=False), Result.UNKNOWN, 0),
        (None, Result.UNKNOWN, 0),
    ),
)
def test_what_a_purchase_counts_as(records, result: Result, kept: int) -> None:
    found = seen(records)
    assert (found.result, found.kept_minor) == (result, kept)


def test_a_late_return_makes_a_new_version_and_nothing_else_does() -> None:
    records = money(("a", 1, PRICE), ("-a", 20, PRICE))
    first = next_version(None, seen(records))
    assert next_version(first, seen(records, 15)) is first
    second = next_version(first, seen(records, 30))
    assert (second.version, second.result, first.result) == (2, Result.RETURNED, Result.PAID)
    with pytest.raises(ValueError):
        next_version(second, first)


def test_everybody_who_was_assigned_comes_out_again() -> None:
    items = [AssignedPurchase(assigned(f"p-{n}"), PRICE, "INR") for n in range(50)]
    records = {f"p-{n}": replace(money(), purchase_id=f"p-{n}") for n in range(25)}
    done = finish(items, records, read_at=at(8))
    assert [item.assignment for item in done] == [item.assignment for item in items]
    results = Counter(item.outcome.result for item in done if item.outcome)
    assert results == {Result.NOT_PAID: 25, Result.UNKNOWN: 25}


@pytest.mark.parametrize(
    "wrong",
    (
        lambda: money(("a", 1, 0)),
        lambda: money(("a", 1, PRICE), ("a", 2, PRICE)),
        lambda: money(("a", 1, PRICE), ("-a", 2, PRICE + 1)),
        lambda: money(("-a", 2, PRICE)),
        lambda: PurchaseMoney("p-1", PRICE, "rs"),
        lambda: seen(replace(money(), purchase_id="p-2")),
        lambda: outcome_of(assigned(), None, read_at=at(8)),
        lambda: outcome_of(assigned(), money(), read_at=datetime(2027, 1, 1)),
    ),
)
def test_records_that_cannot_be_right_are_refused(wrong) -> None:
    with pytest.raises(ValueError):
        wrong()


# ---- ranges -------------------------------------------------------------------------------------


def test_wilson_and_newcombe_give_the_published_example() -> None:
    # Newcombe 1998, example (a): 56/70 against 48/80, method 10: 0.0524 to 0.3339.
    found = difference([Part(1, 70, 56)], [Part(1, 80, 48)], confidence=0.95)
    assert (round(found.low, 4), round(found.high, 4)) == (0.0524, 0.3339)
    # Wilson, 0 of 10: 0 to 0.2775.
    assert wilson(0, 10, 1.959964) == pytest.approx((0, 0.2775), abs=1e-4)


def test_the_range_for_money_is_the_one_for_shares_when_all_prices_are_equal() -> None:
    share = difference([Part(1, 900, 100)], [Part(1, 100, 8)], confidence=0.95)
    rupees = difference(
        [Part(1, 900, 100 * PRICE, PRICE)], [Part(1, 100, 8 * PRICE, PRICE)], confidence=0.95
    )
    for name in ("low", "middle", "high"):
        assert getattr(rupees, name) == pytest.approx(getattr(share, name) * PRICE)


def test_the_sizes_of_the_measurement_plan() -> None:
    # In the row for 20% the plan names 2,453 as contacted. That is both groups together.
    for share, control, contacted in ((0.5, 880, 880), (0.2, 491, 1962), (0.1, 419, 3768)):
        found = purchases_needed(0.08, 0.12, control_share=share)
        assert found == pytest.approx((control, contacted), rel=0.003)
        rise = smallest_visible_rise([Size(1, round(found[0]), round(found[1]), 0.08)])
        assert rise == pytest.approx(0.04, rel=0.002)


def test_a_smaller_group_can_only_show_a_larger_rise() -> None:
    rises = [smallest_visible_rise([Size(1, n, 9 * n, 0.08)]) for n in (100, 400, 1600)]
    assert rises == sorted(rises, reverse=True) and rises[0] > 0.08
    assert smallest_visible_rise([Size(1, 2, 2, 0.5)]) is None


# ---- extra money --------------------------------------------------------------------------------


def shop(
    control: Sequence[int], contacted: Sequence[int], *, price: int = PRICE, generation: int = 1
) -> list[AssignedPurchase]:
    """(paid, not paid, unknown) in each group, all with one price."""
    items = []
    ppm = 100_000 if generation == 1 else 300_000
    for side, counts in ((True, control), (False, contacted)):
        for result, count in zip(
            (Result.PAID, Result.NOT_PAID, Result.UNKNOWN), counts, strict=True
        ):
            for number in range(count):
                name = f"{generation}-{price}-{side}-{result}-{number}"
                item = replace(
                    assigned("x", ppm, generation),
                    purchase_id=name,
                    draw=0 if side else ONE - 1,
                    group=Group.CONTROL if side else Group.CONTACTED,
                )
                outcome = outcome_of(
                    item,
                    PurchaseMoney(
                        name,
                        price,
                        "INR",
                        (Capture(name, price, at(1)),) if result is Result.PAID else (),
                        state_known=result is not Result.UNKNOWN,
                    ),
                    read_at=at(8),
                )
                items.append(AssignedPurchase(item, price, "INR", outcome))
    return items


def test_without_enough_finished_purchases_there_are_only_counts() -> None:
    found = estimate(shop((9, 90, 0), (200, 800, 0)))
    assert found.finding is Finding.NOT_ENOUGH
    assert (found.control.finished, found.control.paid, found.contacted.paid) == (99, 9, 200)
    assert found.share is found.money_minor is found.smallest_visible_rise is None
    # Unknown ones do not fill the group.
    assert estimate(shop((9, 90, 50), (200, 800, 0))).finding is Finding.NOT_ENOUGH
    assert estimate(shop((10, 90, 0), (200, 800, 0))).share is not None


def test_without_a_control_group_nothing_is_called_extra() -> None:
    assert estimate(shop((0, 0, 0), (500, 500, 0))).finding is Finding.NO_CONTROL_GROUP
    assert estimate([]).finding is Finding.NO_CONTROL_GROUP


def test_a_range_with_zero_says_not_known_and_never_no_effect() -> None:
    found = estimate(shop((10, 110, 0), (90, 990, 0)))
    assert found.finding is Finding.NOT_KNOWN
    assert found.share.whole.low < 0 < found.share.whole.high
    assert found.smallest_visible_rise > 0.05
    assert not any("no_effect" in item.value or "zero" in item.value for item in Finding)


def test_more_and_less_need_the_whole_range() -> None:
    more = estimate(shop((40, 460, 0), (900, 3600, 0)))
    less = estimate(shop((150, 350, 0), (450, 4050, 0)))
    assert (more.finding, less.finding) == (Finding.MORE, Finding.LESS)
    assert more.share.whole.middle == pytest.approx(0.12)
    assert more.money_minor.middle == pytest.approx(0.12 * PRICE * 4500)


def test_unknown_purchases_are_shown_for_both_possibilities() -> None:
    clear = estimate(shop((40, 460, 0), (900, 3600, 0)))
    found = estimate(shop((40, 460, 0), (900, 2600, 1000)))
    assert found.share.unknown_not_paid.middle == pytest.approx(clear.share.whole.middle)
    assert found.share.unknown_paid.middle > found.share.unknown_not_paid.middle
    for one in (found.share.unknown_paid, found.share.unknown_not_paid):
        assert found.share.whole.low <= one.low and one.high <= found.share.whole.high
    # Unknown in the control group could all have paid. Then nothing is certain any more.
    assert estimate(shop((40, 360, 100), (900, 3600, 0))).finding is Finding.NOT_KNOWN


def test_two_shares_of_the_control_group_are_never_poured_together() -> None:
    # In each period both groups pay alike. Together, contact would look harmful.
    first = shop((10, 90, 0), (900, 8100, 0))
    second = shop((600, 1400, 0), (1500, 3500, 0), generation=2)
    found = estimate(first + second)
    assert found.share.whole.middle == pytest.approx(0)
    poured = 2400 / 14_000 - 610 / 2100
    assert poured < -0.1


def test_a_generation_with_a_nearly_empty_group_is_left_out_and_said_so() -> None:
    found = estimate(
        shop((40, 460, 0), (900, 3600, 0)) + shop((1, 4, 0), (500, 0, 0), generation=2)
    )
    assert found.left_out == 505
    assert found.share.whole.middle == pytest.approx(0.12)


def test_the_total_counts_each_period_by_its_contacted_purchases() -> None:
    first = shop((50, 450, 0), (1350, 3150, 0))  # 10% against 30%
    second = shop((250, 2250, 0), (250, 2250, 0), generation=2)  # the same in both
    found = estimate(first + second)
    assert found.money_minor.middle == pytest.approx(0.2 * 4500 * PRICE)
    assert found.money_per_purchase_minor.whole.middle == pytest.approx(0.1 * PRICE)


def test_nobody_paying_in_a_small_group_does_not_promise_a_fine_eye() -> None:
    assert estimate(shop((0, 100, 0), (0, 900, 0))).smallest_visible_rise > 0.03


def test_a_period_with_few_controls_does_not_look_sharper_than_it_is() -> None:
    first, second = shop((16, 184, 0), (304, 3496, 0)), shop((160, 1840, 0), (160, 1840, 0))
    second = [
        replace(
            i,
            assignment=replace(
                i.assignment, generation=2, purchase_id="2" + i.assignment.purchase_id
            ),
            outcome=replace(i.outcome, purchase_id="2" + i.assignment.purchase_id),
        )
        for i in second
    ]
    # Poured together, 2,200 controls would promise 1.8 points.
    assert estimate(first + second).smallest_visible_rise > 0.025


def test_large_and_small_purchases_are_compared_with_their_like() -> None:
    items = shop((20, 80, 0), (180, 720, 0)) + shop((5, 95, 0), (45, 855, 0), price=2_000_000)
    found = estimate(items)
    assert found.share.whole.middle == pytest.approx(0)
    assert found.money_per_purchase_minor.whole.middle == pytest.approx(0)
    assert {amount_band(p) for p in (99_999, 100_000, 999_999, 1_000_000)} == {
        "below_1000",
        "1000_to_9999",
        "10000_or_more",
    }


def test_waiting_purchases_are_counted_and_not_judged() -> None:
    items = shop((40, 460, 0), (900, 3600, 0))
    waiting = [
        replace(item, outcome=None, assignment=replace(item.assignment, purchase_id=f"w{n}"))
        for n, item in enumerate(items[:30])
    ]
    found = estimate(items + waiting)
    assert (found.control.waiting, found.control.assigned) == (30, 530)
    assert found.share == estimate(items).share


@pytest.mark.parametrize(
    "change",
    (
        lambda item: item,
        lambda item: replace(
            item,
            assignment=replace(item.assignment, purchase_id="n", shop_id="other"),
            outcome=None,
        ),
        lambda item: replace(
            item,
            assignment=replace(item.assignment, purchase_id="n"),
            currency="USD",
            outcome=None,
        ),
        lambda item: replace(
            item,
            assignment=replace(item.assignment, purchase_id="n", control_ppm=200_000),
            outcome=replace(item.outcome, purchase_id="n"),
        ),
    ),
)
def test_what_cannot_be_added_is_refused(change) -> None:
    items = shop((40, 460, 0), (900, 3600, 0))
    with pytest.raises(ValueError):
        estimate([*items, change(items[0])])


# ---- the other number ---------------------------------------------------------------------------


def test_a_credit_is_counted_but_never_called_extra() -> None:
    found = paid_through_us(
        [
            RouteCredit("a", "original_order", 500, "INR"),
            RouteCredit("b", "payment_link", 700, "INR"),
            RouteCredit("c", "payment_link", 900, "USD"),
        ]
    )
    assert [(item.currency, item.payments, item.amount_minor) for item in found] == [
        ("INR", 2, 1200),
        ("USD", 1, 900),
    ]
    with pytest.raises(ValueError):
        paid_through_us([RouteCredit("a", "payment_link", 1, "INR")] * 2)


def imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
        elif isinstance(node, ast.Import):
            found |= {item.name for item in node.names}
    return found


def test_the_two_numbers_and_the_other_sessions_stay_apart() -> None:
    ours = [*(DOMAIN / "experiments").glob("*.py"), *(DOMAIN / "strategy").glob("*.py")]
    assert len(ours) > 10
    for path in ours:
        used = {name for name in imports(path) if name.startswith("app.")}
        assert all(
            name.startswith(("app.domain.experiments", "app.domain.strategy")) for name in used
        )
        assert "app.domain.experiments.through_us" not in used
    assert not {n for n in imports(DOMAIN / "experiments/through_us.py") if n.startswith("app")}
    # An outcome has no place for a credit, so a payment without one counts as well.
    assert not {"credit", "route"} & set(PurchaseMoney.__dataclass_fields__)
