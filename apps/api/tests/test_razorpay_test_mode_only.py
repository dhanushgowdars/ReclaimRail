"""Only a Test Mode key may ask Razorpay.

The classes for links, contacts and notices refuse another key themselves, and so do their
factories. The classes for orders and outages do not: there only the factory refuses, and the last
test holds that the product builds them nowhere else.
"""

import ast
import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx2
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.razorpay.orders import create_razorpay_order_provider
from app.integrations.razorpay.payment_customers import (
    RazorpayPaymentCustomerProvider,
    create_razorpay_payment_customer_provider,
)
from app.integrations.razorpay.payment_link_notifications import (
    RazorpayPaymentLinkNotificationMedium,
    RazorpayPaymentLinkNotificationProvider,
    create_razorpay_payment_link_notification_provider,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLinkProvider,
    create_razorpay_payment_link_provider,
)
from app.workers import (
    recovery_action_worker,
    recovery_compensation_worker,
    recovery_message_worker,
    recovery_outcome_worker,
)

APP = Path(__file__).resolve().parents[1] / "app"
SECRET = "a-very-private-secret"  # noqa: S105
REFUSED = [
    "rzp_live_Private123",
    "RZP_TEST_Private123",
    "Rzp_test_Private123",
    "rzp_test-Private123",
    "x rzp_test_Private123",
    "Private123",
    "",
    "   ",
]
FACTORIES: list[Callable[..., Any]] = [
    create_razorpay_payment_link_provider,
    create_razorpay_payment_customer_provider,
    create_razorpay_payment_link_notification_provider,
    # The older one, so that all of them keep one rule.
    create_razorpay_order_provider,
]
CLASSES: list[Callable[..., Any]] = [
    RazorpayPaymentLinkProvider,
    RazorpayPaymentCustomerProvider,
    RazorpayPaymentLinkNotificationProvider,
]
WORKERS: list[tuple[Any, Callable[..., Any]]] = [
    (recovery_action_worker, recovery_action_worker.run_recovery_action_worker),
    (recovery_message_worker, recovery_message_worker.run_recovery_message_worker),
    (recovery_outcome_worker, recovery_outcome_worker.run_recovery_outcome_worker),
    (recovery_compensation_worker, recovery_compensation_worker.run_recovery_compensation_worker),
]


def settings(key: str | None, secret: str | None = SECRET) -> Settings:
    return Settings(
        _env_file=None,
        razorpay_key_id=SecretStr(key) if key is not None else None,
        razorpay_key_secret=SecretStr(secret) if secret is not None else None,
    )


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[httpx2.Request]:
    """Every request that would have left this computer."""
    found: list[httpx2.Request] = []

    async def note(self: object, request: httpx2.Request) -> httpx2.Response:
        found.append(request)
        raise httpx2.ConnectError("This test reaches nobody", request=request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", note)
    return found


@pytest.mark.parametrize("key", REFUSED)
@pytest.mark.parametrize("factory", FACTORIES)
def test_no_provider_is_made_for_another_key(
    factory: Callable[..., Any], key: str, asked: list[httpx2.Request]
) -> None:
    assert factory(settings(key)) is None
    assert asked == []


@pytest.mark.parametrize("factory", FACTORIES)
def test_a_test_mode_key_still_gets_its_provider(factory: Callable[..., Any]) -> None:
    assert factory(settings("rzp_test_Key")) is not None
    # As in orders.py: spaces around a value of a settings file are no part of it.
    assert factory(settings("  rzp_test_Key\n")) is not None
    assert factory(settings("rzp_test_Key", None)) is None
    assert factory(settings("rzp_test_Key", "  ")) is None
    assert factory(settings(None)) is None


@pytest.mark.parametrize("key", REFUSED)
@pytest.mark.parametrize("made", CLASSES)
def test_the_class_itself_refuses_another_key(made: Callable[..., Any], key: str) -> None:
    """So nobody gets round the factory."""
    with pytest.raises(ValueError, match="Razorpay Key ID") as refused:
        made(key_id=key, key_secret=SECRET)
    assert SECRET not in str(refused.value)
    assert not key.strip() or key.strip() not in str(refused.value)


def test_a_live_key_stops_every_use_before_a_request(asked: list[httpx2.Request]) -> None:
    """The three things that these providers do: read a link, read a contact, write to a customer.

    The Test Mode key beside it proves that the same calls would have left.
    """

    async def use(key: str) -> None:
        links = create_razorpay_payment_link_provider(settings(key))
        customers = create_razorpay_payment_customer_provider(settings(key))
        notices = create_razorpay_payment_link_notification_provider(settings(key))
        calls = [
            links and links.fetch_payment_link("plink_1"),
            customers and customers.fetch_payment_customer("pay_1"),
            notices
            and notices.send_notification(
                payment_link_id="plink_1", medium=RazorpayPaymentLinkNotificationMedium.SMS
            ),
        ]
        await asyncio.gather(*(call for call in calls if call), return_exceptions=True)

    asyncio.run(use("rzp_live_Private123"))
    assert asked == []
    asyncio.run(use("rzp_test_Private123"))
    assert len(asked) == 3


@pytest.mark.parametrize("worker", WORKERS, ids=lambda pair: pair[0].__name__.split(".")[-1])
@pytest.mark.parametrize(
    ("key", "secret", "says"),
    [
        ("rzp_live_Private123", SECRET, "not a Test Mode key"),
        ("RZP_TEST_Private123", SECRET, "not a Test Mode key"),
        ("   ", SECRET, "RECLAIMRAIL_RAZORPAY_KEY_ID is missing"),
        (None, SECRET, "RECLAIMRAIL_RAZORPAY_KEY_ID is missing"),
        ("rzp_test_Private123", None, "RECLAIMRAIL_RAZORPAY_KEY_SECRET is missing"),
    ],
)
def test_a_worker_says_what_is_wrong_and_never_the_key(
    monkeypatch: pytest.MonkeyPatch,
    asked: list[httpx2.Request],
    worker: tuple[Any, Callable[..., Any]],
    key: str | None,
    secret: str | None,
    says: str,
) -> None:
    module, run = worker
    database = MagicMock()
    monkeypatch.setattr(module, "get_settings", lambda: settings(key, secret))
    monkeypatch.setattr(module, "get_session_factory", database)
    with pytest.raises(RuntimeError, match=says) as stopped:
        asyncio.run(run(run_once=True))
    assert "Private123" not in str(stopped.value) and SECRET not in str(stopped.value)
    assert asked == []
    database.assert_not_called()


def test_the_product_builds_these_providers_only_in_their_factories() -> None:
    names = {made.__name__ for made in CLASSES} | {
        "RazorpayOrderProvider",
        "RazorpayDowntimeClient",
    }
    built = {
        (path.relative_to(APP).as_posix(), node.func.id)
        for path in APP.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names
    }
    assert built == {
        ("integrations/razorpay/payment_links.py", "RazorpayPaymentLinkProvider"),
        ("integrations/razorpay/payment_customers.py", "RazorpayPaymentCustomerProvider"),
        (
            "integrations/razorpay/payment_link_notifications.py",
            "RazorpayPaymentLinkNotificationProvider",
        ),
        ("integrations/razorpay/orders.py", "RazorpayOrderProvider"),
        ("integrations/razorpay/downtimes.py", "RazorpayDowntimeClient"),
    }
