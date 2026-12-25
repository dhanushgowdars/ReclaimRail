"""Run the same-order proof step by step: python -m studies.same_order_proof --help

Needs the Test Mode keys of the API (RECLAIMRAIL_RAZORPAY_KEY_ID and _KEY_SECRET). It never prints
or saves them, refuses keys that are not Test Mode, and makes at most five orders. It needs no
database and starts no worker, sends no message and changes no account setting.
"""

import argparse
import asyncio
import json
import sys
from typing import Any, cast
from uuid import uuid4

import uvicorn

from app.core.config import Settings
from app.integrations.razorpay.orders import (
    RazorpayOrderProvider,
    RazorpayOrderProviderError,
    RazorpayOrderRequest,
    create_razorpay_order_provider,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkRequest,
    create_razorpay_payment_link_provider,
)
from studies.same_order_proof.page import build_app
from studies.same_order_proof.proof import (
    AMOUNT_MINOR,
    MAX_ORDERS,
    Log,
    ProofStop,
    judge,
    mask,
    masked_order,
    masked_payments,
    stop_reason,
)

PORT = 8765


class HeldOrderRequest(RazorpayOrderRequest):
    """One order whose payment is captured by hand. The account setting stays as it is."""

    def to_provider_payload(self) -> dict[str, object]:
        return super().to_provider_payload() | {
            "payment": {
                "capture": "manual",
                "capture_options": {"manual_expiry_period": 7200, "refund_speed": "normal"},
            }
        }


def key_state(settings: Settings) -> str:
    """Say what is configured without showing any part of a key."""
    key, secret = settings.razorpay_key_id, settings.razorpay_key_secret
    if key is None or not key.get_secret_value().strip():
        return "key ID missing"
    if secret is None or not secret.get_secret_value().strip():
        return "key secret missing"
    if not key.get_secret_value().strip().startswith("rzp_test_"):
        return "NOT a Test Mode key"
    return "Test Mode"


def require_provider(settings: Settings) -> RazorpayOrderProvider:
    provider = create_razorpay_order_provider(settings)
    if provider is None:
        raise ProofStop(f"Stopped before any call: {key_state(settings)}")
    return provider


async def create(log: Log, provider: RazorpayOrderProvider, label: str, *, held: bool) -> None:
    log.reserve_order(label, "POST /v1/orders")
    kind = HeldOrderRequest if held else RazorpayOrderRequest
    order = await provider.create_order(
        kind(amount_minor=AMOUNT_MINOR, currency="INR", receipt=f"m1_{uuid4().hex[:20]}")
    )
    log.remember_order(label, order.order_id)
    log.add(
        "order_created",
        label=label,
        capture="manual, this order only" if held else "account setting",
        order={"id": order.order_id, "status": order.status.value, "amount": order.amount_minor},
    )


async def read(log: Log, provider: RazorpayOrderProvider, label: str) -> None:
    order_id = log.orders()[label]
    order = cast(dict[str, Any], await provider._read_order(order_id))
    raw = cast(dict[str, Any], await provider._read_order(order_id, "/payments"))
    payments = masked_payments(raw)
    log.add(
        "read",
        label=label,
        operation="GET /v1/orders/{id} and /payments",
        order=masked_order(order),
        payments=payments,
    )
    if why := stop_reason(payments):
        log.add("stopped", label=label, why=why)
        raise ProofStop(why)


async def link(log: Log, settings: Settings, original: str) -> None:
    provider = create_razorpay_payment_link_provider(settings)
    if provider is None:
        raise ProofStop("Payment links are not configured")
    original_id = log.orders()[original]
    log.reserve_order("link", "POST /v1/payment_links")
    made = await provider.create_payment_link(
        RazorpayPaymentLinkRequest(
            amount_minor=AMOUNT_MINOR,
            currency="INR",
            reference_id=f"m1_{uuid4().hex[:20]}",
            description="ReclaimRail same-order proof (Test Mode)",
        )
    )
    seen = await provider.fetch_payment_link(made.payment_link_id)
    log.add(
        "link_read",
        label="link",
        operation="GET /v1/payment_links/{id}",
        link_id=seen.payment_link_id,
        status=seen.status.value,
        order_id=seen.order_id,
        same_as_original=seen.order_id == original_id,
    )


def parse(arguments: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m studies.same_order_proof")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="show whether Test Mode keys are set; no call")
    commands.add_parser("page", help=f"open http://127.0.0.1:{PORT} for the browser steps")
    commands.add_parser("verdict", help="say what the saved evidence shows; no call")
    made = commands.add_parser("create", help="make one Test Mode order of Rs 100")
    made.add_argument("label")
    made.add_argument("--held", action="store_true", help="manual capture for this order only")
    for name in ("read", "link"):
        commands.add_parser(name).add_argument("label")
    noted = commands.add_parser("note", help="save what you saw; no personal data")
    noted.add_argument("label")
    noted.add_argument("text")
    return parser.parse_args(arguments)


def run(options: argparse.Namespace, settings: Settings, log: Log) -> None:
    if options.command == "check":
        used = sum(event["kind"] == "creation_requested" for event in log.events())
        print(f"Keys: {key_state(settings)}. Orders used: {used} of {MAX_ORDERS}.")
        return
    if options.command == "verdict":
        verdict = judge(log.events())
        print(json.dumps({"result": verdict.result, **verdict.answers}, indent=2))
        return
    if options.command == "note":
        log.add("note", label=options.label, text=options.text[:500])
        return

    provider = require_provider(settings)
    if options.command == "page":
        log.refuse_when_stopped()
        print(f"Open http://127.0.0.1:{PORT}   Stop with Ctrl+C")
        app = build_app(log, provider.checkout_key_id)
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
        return
    if options.command == "create":
        asyncio.run(create(log, provider, options.label, held=options.held))
    elif options.label not in log.orders():
        raise ProofStop(f"There is no order {options.label!r}")
    elif options.command == "read":
        asyncio.run(read(log, provider, options.label))
    else:
        asyncio.run(link(log, settings, options.label))
    print(mask(json.dumps(log.events()[-1], indent=2)))


def main() -> int:
    try:
        run(parse(None), Settings(), Log())
    except ProofStop as stop:
        print(stop, file=sys.stderr)
        return 2
    except (RazorpayOrderProviderError, RazorpayPaymentLinkProviderError) as error:
        Log().add("provider_error", error=str(error), status_code=error.status_code)
        print(f"Razorpay: {error} (HTTP {error.status_code})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
