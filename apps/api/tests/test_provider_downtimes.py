"""Records of announced outages: order of notices, matching of payments, and our own detector."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import permutations

import pytest

from app.domain.incidents import IncidentSeverity
from app.domain.incidents.downtime import (
    CONFIRMED_FOR,
    DowntimeSeverity,
    DowntimeState,
    DowntimeStatus,
    Instrument,
    Match,
    NoticeEffect,
    NoticeOrigin,
    PaymentRail,
    ProviderDowntime,
    apply_notice,
    match_payment,
    not_known_any_more,
)
from app.domain.incidents.fusion import FusedOutage, OutageBasis, OwnSignal, fuse, same_outage
from app.domain.incidents.lifecycle import EvidenceKind

START = datetime(2026, 12, 27, 9, tzinfo=UTC)
HDFC = Instrument(bank="hdfc")


def at(minute: float) -> datetime:
    return START + timedelta(minutes=minute)


def notice(
    minute: float = 0,
    status: DowntimeStatus = DowntimeStatus.STARTED,
    *,
    name: str = "down_1",
    method: str = "netbanking",
    instrument: Instrument = HDFC,
    severity: DowntimeSeverity = DowntimeSeverity.HIGH,
    origin: NoticeOrigin = NoticeOrigin.PROVIDER_TEST_MODE,
    begins: float = 0,
    ends: float | None = None,
    account: str | None = "acc_1",
    unknown: tuple[str, ...] = (),
) -> ProviderDowntime:
    return ProviderDowntime(
        downtime_id=name,
        method=method,
        instrument=instrument,
        status=status,
        severity=severity,
        scheduled=status is DowntimeStatus.SCHEDULED,
        begins_at=at(begins),
        ends_at=at(ends) if ends is not None else None,
        updated_at=at(minute),
        confirmed_at=at(minute),
        origin=origin,
        account_id=account,
        unknown_fields=unknown,
    )


RESOLVED = notice(30, DowntimeStatus.RESOLVED, ends=29)


def test_every_order_of_the_same_notices_gives_the_same_record() -> None:
    heard = [
        notice(0),
        notice(5, DowntimeStatus.UPDATED, severity=DowntimeSeverity.MEDIUM),
        notice(5, DowntimeStatus.UPDATED, severity=DowntimeSeverity.HIGH),
        RESOLVED,
    ]
    (record,) = every_result([*heard, heard[1]])
    assert replace(record, severities=RESOLVED.severities) == RESOLVED


def every_result(heard: list[ProviderDowntime]) -> set[ProviderDowntime]:
    ends = set()
    for order in permutations(heard):
        known = None
        for item in order:
            known, _ = apply_notice(known, item)
        assert known is not None
        ends.add(known)
    return ends


GONE = not_known_any_more(notice(0), asked_at=at(30))


@pytest.mark.parametrize(
    "heard",
    [
        [notice(0), notice(20, DowntimeStatus.UPDATED), GONE],
        [notice(0), GONE, replace(notice(0), confirmed_at=at(40))],
        [notice(20, DowntimeStatus.UPDATED), replace(notice(0), confirmed_at=at(30))],
        [notice(0), notice(0, instrument=Instrument(bank="icic")), notice(0, unknown=("x",))],
        [notice(0), notice(0, DowntimeStatus.SCHEDULED, begins=60), GONE],
    ],
)
def test_the_order_does_not_matter_while_it_goes_on_either(heard: list[ProviderDowntime]) -> None:
    (record,) = every_result(heard)
    assert record.confirmed_at == max(item.confirmed_at for item in heard)


def test_a_later_severity_does_not_rewrite_the_past() -> None:
    known = notice(0)
    for later in (
        notice(20, DowntimeStatus.UPDATED, severity=DowntimeSeverity.LOW),
        notice(29, DowntimeStatus.RESOLVED, severity=DowntimeSeverity.LOW, ends=29),
    ):
        known, _ = apply_notice(known, later)
    assert known.covers(at(5)) and known.severity is DowntimeSeverity.LOW
    assert known.severity_at(at(5)) is DowntimeSeverity.HIGH
    assert known.severity_at(at(25)) is DowntimeSeverity.LOW
    assert known.severity_at(at(-5)) is DowntimeSeverity.HIGH, "nothing older is known"


def test_a_late_start_never_opens_a_finished_downtime_again() -> None:
    for late in (notice(0), notice(45, DowntimeStatus.UPDATED)):
        known, _ = apply_notice(RESOLVED, late)
        assert known.status is DowntimeStatus.RESOLVED and known.ends_at == RESOLVED.ends_at
        assert known.state_at(at(46)) is DowntimeState.ENDED and not known.covers(at(40))
        assert apply_notice(known, late) == (known, NoticeEffect.IGNORED)


def test_the_same_notice_again_only_confirms() -> None:
    again = replace(notice(0), confirmed_at=at(10))
    known, effect = apply_notice(notice(0), again)
    assert effect is NoticeEffect.CONFIRMED
    assert known.confirmed_at == at(10)
    assert known.evidence_id == notice(0).evidence_id, "a new look is not new evidence"


@pytest.mark.parametrize(
    "other",
    [
        notice(name="down_2"),
        notice(account="acc_2"),
        notice(origin=NoticeOrigin.REPLAY),
    ],
)
def test_notices_of_another_shop_or_origin_are_never_mixed(other: ProviderDowntime) -> None:
    with pytest.raises(ValueError):
        apply_notice(notice(), other)


def test_silence_ends_the_effect_but_not_the_outage() -> None:
    known = notice(0)
    assert known.state_at(at(0) + CONFIRMED_FOR) is DowntimeState.ACTIVE
    assert known.state_at(at(16)) is DowntimeState.UNCONFIRMED
    assert not known.ended
    assert known.covers(at(10)) and not known.covers(at(16)) and not known.covers(at(-1))


def test_a_planned_downtime_counts_only_after_its_start_was_confirmed() -> None:
    planned = notice(0, DowntimeStatus.SCHEDULED, begins=60, ends=90)
    assert planned.state_at(at(10)) is DowntimeState.PLANNED
    assert planned.state_at(at(61)) is DowntimeState.UNCONFIRMED
    assert not planned.covers(at(61))

    started, _ = apply_notice(planned, notice(60, begins=60, ends=90))
    assert started.state_at(at(61)) is DowntimeState.ACTIVE
    cancelled, _ = apply_notice(planned, notice(20, DowntimeStatus.CANCELLED, begins=60, ends=90))
    assert cancelled.state_at(at(61)) is DowntimeState.ENDED and not cancelled.covers(at(61))


def test_a_named_end_that_passed_is_not_active_any_more() -> None:
    known = notice(0, begins=0, ends=10)
    assert known.state_at(at(9)) is DowntimeState.ACTIVE
    assert known.state_at(at(11)) is DowntimeState.UNCONFIRMED
    assert not known.covers(at(11))


def test_a_vanished_downtime_is_over_and_comes_back_only_with_a_new_answer() -> None:
    gone = not_known_any_more(notice(10), asked_at=at(20))
    assert gone.state_at(at(21)) is DowntimeState.ENDED
    assert gone.covers(at(9)) and not gone.covers(at(15)), "it was last seen at minute 10"

    assert apply_notice(gone, notice(10)) == (gone, NoticeEffect.IGNORED)
    back, effect = apply_notice(gone, replace(notice(10), confirmed_at=at(25)))
    assert effect is NoticeEffect.CHANGED and not back.ended
    finished, _ = apply_notice(gone, RESOLVED)
    assert replace(finished, severities=RESOLVED.severities) == RESOLVED
    assert not_known_any_more(RESOLVED, asked_at=at(40)) is RESOLVED


def rail(
    method: str = "netbanking",
    instrument: Instrument = HDFC,
    *,
    account: str | None = "acc_1",
    simulated: bool = False,
) -> PaymentRail:
    return PaymentRail(method, instrument, account, simulated)


CREDIT = Instrument(issuer="sbin", card_type="credit")


@pytest.mark.parametrize(
    ("downtime", "used", "expected", "missing"),
    [
        (notice(), rail(), Match.SAME_INSTRUMENT, ()),
        (notice(), rail(instrument=Instrument(bank="icic")), Match.NONE, ()),
        (notice(), rail(instrument=Instrument()), Match.NOT_SURE, ("bank",)),
        (notice(), rail("upi"), Match.NONE, ()),
        (notice(), rail(account="acc_2"), Match.NONE, ()),
        (notice(), rail(account=None), Match.SAME_INSTRUMENT, ()),
        (notice(), PaymentRail(), Match.NONE, ()),
        # Something in the notice that we do not know could exclude this payment.
        (notice(unknown=("region",)), rail(), Match.NOT_SURE, ("region",)),
        (notice(instrument=Instrument()), rail(), Match.SAME_INSTRUMENT, ()),
        (
            notice(method="card", instrument=CREDIT),
            rail("card", Instrument(issuer="sbin", card_type="debit")),
            Match.NONE,
            (),
        ),
        (
            notice(method="card", instrument=CREDIT),
            rail("card", Instrument(issuer="sbin")),
            Match.NOT_SURE,
            ("card_type",),
        ),
        (
            notice(method="card", instrument=Instrument(network="all")),
            rail("card", Instrument(network="visa")),
            Match.SAME_INSTRUMENT,
            (),
        ),
        (
            notice(method="upi", instrument=Instrument(vpa_handle="all")),
            rail("upi", Instrument()),
            Match.SAME_INSTRUMENT,
            (),
        ),
        (
            notice(method="upi", instrument=Instrument(psp="google_pay")),
            rail("upi", Instrument(vpa_handle="oksbi")),
            Match.SAME_INSTRUMENT,
            (),
        ),
        (
            notice(method="upi", instrument=Instrument(psp="google_pay")),
            rail("upi", Instrument(vpa_handle="ybl")),
            Match.NONE,
            (),
        ),
        # The handles of this app are not documented, so a handle proves nothing.
        (
            notice(method="upi", instrument=Instrument(psp="phonepe")),
            rail("upi", Instrument(vpa_handle="ybl")),
            Match.NOT_SURE,
            ("psp",),
        ),
        (notice(origin=NoticeOrigin.REPLAY), rail(), Match.NONE, ()),
        (notice(origin=NoticeOrigin.REPLAY), rail(simulated=True), Match.SAME_INSTRUMENT, ()),
    ],
)
def test_a_payment_matches_only_what_is_known_to_be_the_same(
    downtime: ProviderDowntime, used: PaymentRail, expected: Match, missing: tuple[str, ...]
) -> None:
    assert match_payment(downtime, used) == (expected, missing)


def own(
    bank: str | None = "hdfc",
    *,
    method: str | None = "netbanking",
    kind: EvidenceKind = EvidenceKind.PROVIDER_EVENTS,
    first: float = 5,
    last: float = 10,
    account: str | None = "acc_1",
) -> OwnSignal:
    return OwnSignal(
        "incident-1", method, bank, IncidentSeverity.HIGH, kind, at(first), at(last), account
    )


def test_the_notice_is_first_and_our_own_payments_confirm_it() -> None:
    (before,) = fuse([notice()], [], now=at(2))
    assert before.basis is OutageBasis.PROVIDER_NOTICE and before.own_severity is None

    (both,) = fuse([notice(8)], [own()], now=at(10))
    assert both.basis is OutageBasis.BOTH
    assert (both.notice_severity, both.own_severity) == (
        DowntimeSeverity.HIGH,
        IncidentSeverity.HIGH,
    )
    assert both.begins_at == at(0)


def test_an_outage_that_nobody_announced_still_counts() -> None:
    (alone,) = fuse([], [own()], now=at(10))
    assert alone.basis is OutageBasis.OWN_PAYMENTS
    assert alone.notice is None and not alone.notice_over_but_own_continues


def test_a_resolved_notice_never_hides_payments_that_still_fail() -> None:
    (left,) = fuse([RESOLVED], [own(last=40)], now=at(41))
    assert left.basis is OutageBasis.OWN_PAYMENTS and left.notice_over_but_own_continues
    # An old downtime of the same bank, long before ours began, has nothing to do with it.
    (other,) = fuse([RESOLVED], [own(first=100, last=110)], now=at(111))
    assert not other.notice_over_but_own_continues and other.notice is None


@pytest.mark.parametrize(
    "different",
    [
        own("icic"),
        own(None),
        own(None, method=None),
        own(method="upi"),
        own(account="acc_2"),
        own(kind=EvidenceKind.SIMULATED_EVENTS),
        own(kind=EvidenceKind.DRILL),
    ],
)
def test_different_outages_stay_two(different: OwnSignal) -> None:
    fused = fuse([notice(8)], [different], now=at(10))
    assert {item.basis for item in fused} == {
        OutageBasis.PROVIDER_NOTICE,
        OutageBasis.OWN_PAYMENTS,
    }


def test_replayed_notices_only_meet_invented_payments() -> None:
    replay = notice(origin=NoticeOrigin.REPLAY)
    assert same_outage(replay, own(kind=EvidenceKind.SIMULATED_EVENTS))
    assert not same_outage(replay, own())
    # Our detector does not separate card types, so it cannot confirm this one.
    card = notice(method="card", instrument=CREDIT)
    assert not same_outage(card, own("sbin", method="card"))
    assert same_outage(
        notice(method="card", instrument=Instrument(issuer="sbin")), own("sbin", method="card")
    )


def test_our_outage_remembers_a_notice_that_went_silent() -> None:
    """Confirmed until minute 30, then unconfirmed or gone. Our payments fail until 50."""
    silent = replace(notice(0), confirmed_at=at(30))
    for item in (silent, not_known_any_more(silent, asked_at=at(35))):
        (outage,) = fuse([item], [own(last=50)], now=at(51))
        assert outage.basis is OutageBasis.OWN_PAYMENTS
        assert outage.notice == item and outage.notice_over_but_own_continues


def test_a_plan_that_never_began_is_not_called_over() -> None:
    for status in (DowntimeStatus.SCHEDULED, DowntimeStatus.CANCELLED):
        (outage,) = fuse([notice(0, status)], [own(first=1, last=50)], now=at(51))
        assert outage.notice is None and not outage.notice_over_but_own_continues


def test_the_same_id_in_two_shops_is_two_outages() -> None:
    found = fuse([notice(), notice(account="acc_2")], [own()], now=at(10))
    assert {(item.basis, item.notice.account_id) for item in found if item.notice} == {
        (OutageBasis.BOTH, "acc_1"),
        (OutageBasis.PROVIDER_NOTICE, "acc_2"),
    }


def test_what_is_planned_over_or_unconfirmed_is_no_outage_now() -> None:
    planned = notice(0, DowntimeStatus.SCHEDULED, name="down_2", begins=60)
    assert fuse([planned, RESOLVED, notice(0, name="down_3")], [], now=at(40)) == ()


def test_impossible_records_cannot_be_made() -> None:
    with pytest.raises(ValueError, match="time zone"):
        replace(notice(), begins_at=datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        replace(notice(), downtime_id="")
    with pytest.raises(ValueError):
        FusedOutage(OutageBasis.BOTH, at(0), notice())
