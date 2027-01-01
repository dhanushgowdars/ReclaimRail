"""Recovery on the original order is off, for one shop in Test Mode, and never half configured."""

from datetime import timedelta

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.services.original_order_service import (
    OriginalOrderLimits,
    original_order_limits,
    original_order_rules,
)

KEY = "k" * 32
COMPLETE: dict[str, object] = {
    "_env_file": None,
    "app_env": "development",
    "original_order_recovery_enabled": True,
    "razorpay_key_id": "rzp_test_abc",
    "razorpay_key_secret": "private-value",
    "razorpay_account_id": "acc_sample",
    "contact_fingerprint_key": KEY,
    "merchant_message_keys": {"acc_sample": KEY},
    "original_order_address_key": KEY,
    "original_order_page_url": "https://pay.example",
    "original_order_shop_account_id": "acc_sample",
    "original_order_shop_name": "Asha Books",
    "original_order_shop_url": "https://shop.example/reclaimrail",
}


def test_everything_new_is_off_and_needs_nothing() -> None:
    settings = Settings(_env_file=None)
    assert settings.original_order_recovery_enabled is False
    assert settings.original_order_early_opening_enabled is False
    assert settings.original_order_fewer_approvals_enabled is False
    assert settings.original_order_address_key is None
    assert original_order_rules(settings) is None
    # The separate link stays the way out unless a setup says otherwise.
    assert settings.original_order_link_fallback_enabled is True


def test_a_complete_test_mode_setup_starts_and_changes_no_safeguard() -> None:
    settings, usual = Settings(**COMPLETE), Settings(_env_file=None)
    assert settings.original_order_recovery_enabled
    rules = original_order_rules(settings)
    assert rules is not None
    assert rules.link_allowed_for("acc_sample") and rules.link_allowed_for("acc_other")
    assert KEY not in repr(rules)
    # The start values of DEC-218. The rules without settings have the same ones.
    assert rules.limits == original_order_limits(usual) == OriginalOrderLimits()
    assert settings.recovery_general_intake_enabled is False
    for name in (
        "recovery_approval_threshold_minor",
        "recovery_approval_ttl_seconds",
        "recovery_payment_link_expiry_hours",
        "new_order_hold_minutes",
    ):
        assert getattr(settings, name) == getattr(usual, name)


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"app_env": "production"}, "not for production"),
        ({"razorpay_key_id": "rzp_live_abc"}, "Test Mode key"),
        ({"razorpay_key_id": None}, "Test Mode key"),
        ({"razorpay_key_secret": " "}, "razorpay_key_secret"),
        ({"contact_fingerprint_key": None}, "honour a stop"),
        ({"original_order_address_key": None}, "original_order_address_key"),
        ({"original_order_shop_account_id": None}, "account of our key"),
        ({"original_order_shop_account_id": "acc_other"}, "account of our key"),
        ({"razorpay_account_id": None}, "account of our key"),
        ({"merchant_message_keys": {}}, "merchant_message_keys"),
        ({"merchant_message_keys": {"acc_other": KEY}}, "merchant_message_keys"),
        ({"original_order_shop_name": "  "}, "original_order_shop_name"),
        ({"original_order_page_url": None}, "original_order_page_url"),
        ({"original_order_page_url": "https://pay.example/r"}, "original_order_page_url"),
        ({"original_order_shop_url": None}, "original_order_shop_url"),
    ],
)
def test_an_incomplete_or_unsafe_setup_stops_the_start(
    changes: dict[str, object], problem: str
) -> None:
    with pytest.raises(ValidationError, match=problem):
        Settings(**(COMPLETE | changes))


def test_the_general_switch_is_no_way_around(  # T-40
) -> None:
    with pytest.raises(ValidationError, match="must stay off beside it"):
        Settings(
            **COMPLETE,
            recovery_general_intake_enabled=True,
            recovery_general_intake_evidence_ref="docs/product/SAME-ORDER-PROOF.md",
        )


@pytest.mark.parametrize("main_switch", [True, False])
@pytest.mark.parametrize(
    "name",
    [
        "original_order_early_opening_enabled",
        "original_order_fewer_approvals_enabled",
        "downtime_reads_enabled",
    ],
)
def test_what_the_owner_has_not_approved_cannot_be_switched_on(
    name: str, main_switch: bool
) -> None:
    with pytest.raises(ValidationError, match=f"{name} waits for a decision of the owner"):
        Settings(**(COMPLETE | {"original_order_recovery_enabled": main_switch, name: True}))


@pytest.mark.parametrize(
    ("address", "allowed"),
    [
        ("https://shop.example/hook", True),
        ("https://shop.example:8443/hook", True),
        ("http://localhost:4000/hook", True),
        ("http://127.0.0.1:4000/hook", True),
        ("http://[::1]:4000/hook", True),
        ("http://shop.example/hook", False),
        ("http://localhost.example/hook", False),
        ("ftp://shop.example/hook", False),
        ("//shop.example/hook", False),
        ("https:///hook", False),
        ("https://user:pass@shop.example/hook", False),
        ("https://shop.example/hook?key=1", False),
        ("https://shop.example/hook#part", False),
        ("https://shop.example:port/hook", False),
        ("https://shop.example/a b", False),
    ],
)
def test_the_address_of_the_shop_is_https_or_this_computer(address: str, allowed: bool) -> None:
    problems = (
        Settings(**COMPLETE)
        .model_copy(update={"original_order_shop_url": address})
        .original_order_problems()
    )
    assert problems == ([] if allowed else ["original_order_shop_url must be an HTTPS address"])


def test_the_hints_need_the_pay_page_and_the_diagnosis() -> None:
    assert not Settings(**COMPLETE).original_order_hints_enabled
    wanted = COMPLETE | {"original_order_hints_enabled": True, "shadow_diagnosis_enabled": True}
    assert Settings(**wanted).original_order_hints_enabled
    for name in ("original_order_recovery_enabled", "shadow_diagnosis_enabled"):
        with pytest.raises(ValidationError, match=f"original_order_hints_enabled needs {name}"):
            Settings(**wanted | {name: False})


def test_the_sentence_of_the_newest_failure_has_its_own_switch() -> None:
    hints = COMPLETE | {"original_order_hints_enabled": True, "shadow_diagnosis_enabled": True}
    assert not Settings(**hints).original_order_newest_hint_enabled
    both = Settings(**hints | {"original_order_newest_hint_enabled": True})
    rules = original_order_rules(both)
    assert rules is not None and rules.hints and rules.newest_hint
    with pytest.raises(ValidationError, match="newest_hint_enabled needs original_order_hints"):
        Settings(**COMPLETE | {"original_order_newest_hint_enabled": True})


@pytest.mark.parametrize("minutes", [4, 24 * 60 + 1])
def test_an_address_lives_between_five_minutes_and_a_day(minutes: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, original_order_address_minutes=minutes)


def test_a_refused_start_names_every_problem_and_no_secret() -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(
            _env_file=None,
            original_order_recovery_enabled=True,
            razorpay_key_id="rzp_live_very_private",
            original_order_address_key=SecretStr("private-address-key-" + KEY),
        )
    text = str(refused.value)
    assert "very_private" not in text and "private-address-key" not in text
    for name in ("razorpay_key_id", "contact_fingerprint_key", "original_order_shop_url"):
        assert name in text


def test_a_refused_start_shows_no_key_whatever_the_reason() -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None, contact_fingerprint_key="short-private")
    assert "contact_fingerprint_key" in str(refused.value)
    assert "short-private" not in str(refused.value)


def test_the_start_values_can_be_changed_within_safe_bounds() -> None:
    limits = original_order_limits(
        Settings(
            _env_file=None,
            original_order_reads_per_address=5,
            original_order_read_pause_seconds=10,
            original_order_confirmation_wait_minutes=30,
            original_order_intent_pauses_minutes=(2, 2),
            original_order_result_pauses_minutes=(1,),
        )
    )
    assert limits == OriginalOrderLimits(
        reads_per_address=5,
        read_pause=timedelta(seconds=10),
        confirmation_wait=timedelta(minutes=30),
        intent_pauses=(timedelta(minutes=2), timedelta(minutes=2)),
        result_pauses=(timedelta(minutes=1),),
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"original_order_reads_per_address": 0},
        {"original_order_reads_per_address": 101},
        {"original_order_read_pause_seconds": 0},
        {"original_order_confirmation_wait_minutes": 14},
        {"original_order_intent_pauses_minutes": ()},
        {"original_order_intent_pauses_minutes": (0, 1)},
        {"original_order_intent_pauses_minutes": (5, 1)},
        {"original_order_result_pauses_minutes": (1,) * 11},
        {"original_order_result_pauses_minutes": (1, 1441)},
    ],
)
def test_a_value_outside_the_bounds_stops_the_start(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **changes)
