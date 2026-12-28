"""Switches, secrets and the contract of what shops, people and agents say. No database."""

import os
import subprocess
import sys
from enum import StrEnum
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.domain.exceptions.rules import Agreement, ExceptionReason
from app.domain.guard.verdict import GuardReason, IntendedAction, Verdict
from app.domain.promises.promise import PromiseState
from app.domain.purchase_endings.late_payments import LatePaymentReason
from app.domain.purchase_endings.reports import PurchaseStatus
from app.main import create_app
from app.services.approval_notice_service import LinkAnswer, NoticeState
from app.webhook_main import create_webhook_app

KEY, OTHER = "k" * 40, "o" * 40
GUARD: dict[str, Any] = {"collect_guard_enabled": True, "contact_fingerprint_key": KEY}
MCP: dict[str, Any] = GUARD | {
    "collect_guard_mcp_enabled": True,
    "collect_guard_mcp_tokens": {"acc_1": OTHER},
}
NOTICES: dict[str, Any] = {
    "approval_notices_enabled": True,
    "approval_notice_key": KEY,
    "approval_notice_page_url": "https://ops.example/approvals",
}

EMAIL_KEY = "re_" + "e" * 30
EMAIL: dict[str, Any] = NOTICES | {
    "approval_notice_transport": "email",
    "approval_notice_email_key": EMAIL_KEY,
    "approval_notice_email_server": "https://mail.example",
    "approval_notice_email_from": "ReclaimRail <notices@shop.example>",
    "approval_notice_email_to": "asha@shop.example",
}


def settings(**values: Any) -> Settings:
    return Settings(**{"_env_file": None, "app_env": "test"} | values)


def test_everything_new_is_off() -> None:
    new = settings()
    assert not any(
        (
            new.exception_shadow_enabled,
            new.approval_notices_enabled,
            new.abandoned_checkout_enabled,
            new.collect_guard_enabled,
            new.collect_guard_mcp_enabled,
            new.payment_promises_enabled,
        )
    )
    assert new.customer_message_ai_mode == "off"
    assert new.approval_notice_transport == "simulated"


def test_complete_switches_are_accepted() -> None:
    assert settings(**MCP).collect_guard_mcp_enabled
    assert settings(**NOTICES).approval_notices_enabled
    assert settings(**EMAIL).approval_notice_transport == "email"


@pytest.mark.parametrize(
    "wrong",
    [
        {"collect_guard_enabled": True},
        MCP | {"collect_guard_enabled": False},
        MCP | {"collect_guard_mcp_tokens": {}},
        MCP | {"collect_guard_mcp_tokens": {"acc_1": "short"}},
        MCP | {"collect_guard_mcp_tokens": {"acc_1": OTHER, "acc_2": OTHER}},
        # One secret never has two jobs.
        MCP | {"collect_guard_mcp_tokens": {"acc_1": KEY}},
        MCP | {"merchant_message_keys": {"acc_1": OTHER}},
        MCP | {"collect_guard_mcp_hosts": ()},
        NOTICES | {"approval_notice_key": None},
        NOTICES | {"contact_fingerprint_key": KEY},
        NOTICES | {"approval_notice_page_url": None},
        NOTICES | {"approval_notice_page_url": "http://ops.example/approvals"},
        NOTICES | {"approval_notice_page_url": "https://ops.example/approvals?x=1"},
        *(EMAIL | {name: None} for name in EMAIL if name.startswith("approval_notice_email_")),
        *(EMAIL | {name: ""} for name in EMAIL if name.startswith("approval_notice_email_")),
        EMAIL | {"approval_notice_email_key": "two words"},
        EMAIL | {"approval_notice_email_key": KEY},
        EMAIL | {"resend_api_key": EMAIL_KEY},
        EMAIL | {"approval_notice_email_server": "http://mail.example"},
        EMAIL | {"approval_notice_email_to": "asha@shop.example,ravi@shop.example"},
        EMAIL | {"app_env": "production"},
        NOTICES | {"app_env": "production"},
        {"abandoned_checkout_after_minutes": 1},
        {"customer_message_ai_mode": "live"},
    ],
)
def test_a_half_set_switch_stops_the_start_and_shows_no_secret(wrong: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as refused:
        settings(**wrong)
    text = str(refused.value)
    assert OTHER not in text and KEY not in text and EMAIL_KEY not in text


def test_each_process_has_its_own_entries() -> None:
    inside, outside = (set(app.openapi()["paths"]) for app in (create_app(), create_webhook_app()))
    for path in ("/merchant/purchase-status", "/guard/v1/collect-check"):
        assert path in outside
    # The process that the internet reaches has no page and no decision of a person.
    assert not any(path.startswith("/recovery") for path in outside)
    assert "/recovery/promises" in inside and "/recovery/approval-notices/decide" in inside


def test_the_package_for_agents_is_loaded_only_when_it_is_used() -> None:
    """It can neither slow down nor stop the start of the process that takes payment events."""
    asked = "import sys, app.webhook_main; print('mcp' in sys.modules)"
    environment = {k: v for k, v in os.environ.items() if "GUARD_MCP" not in k}
    found = subprocess.run(  # noqa: S603
        [sys.executable, "-c", asked],
        capture_output=True,
        text=True,
        check=True,
        env=environment,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert found.stdout.strip() == "False"


@pytest.mark.parametrize(
    ("section", "words"),
    [
        (38, (PurchaseStatus, LatePaymentReason)),
        (39, (ExceptionReason, Agreement)),
        (40, (NoticeState,)),
        (42, (IntendedAction, Verdict, GuardReason)),
        (43, (PromiseState,)),
    ],
)
def test_the_contract_names_every_word(section: int, words: tuple[type[StrEnum], ...]) -> None:
    contract = Path(__file__).resolve().parents[3] / "docs/contracts.md"
    text = contract.read_text(encoding="utf-8").split(f"\n## {section}. ")[1].split("\n## ")[0]
    for kind in words:
        for word in kind:
            assert f"`{word.value}`" in text, word
    assert LinkAnswer.ALREADY_USED.value == "already_used"
