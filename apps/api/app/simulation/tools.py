"""What an approach is allowed to see and do. All approaches get exactly this.

It mirrors what a real shop has: Razorpay's API, its own checkout records and an
outage notice. Nothing here can answer "will this payment succeed later?".
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class AnswerLostError(RuntimeError):
    """Razorpay did not answer. The request may or may not have worked."""


class ReferenceAlreadyUsedError(RuntimeError):
    """Razorpay already has a link with this reference."""


class RequestRefusedError(RuntimeError):
    """Razorpay understood the request and said no."""


class ProcessDiedError(asyncio.CancelledError):
    """Our own process stops here, exactly as if it was killed."""


@dataclass(frozen=True, slots=True)
class LinkView:
    link_id: str
    reference: str
    status: str
    amount_minor: int
    paid_by: str | None
    expires_at: float


@dataclass(frozen=True, slots=True)
class PaymentView:
    payment_id: str
    order_id: str
    amount_minor: int
    status: str
    method: str
    created_at: float
    error_code: str | None
    error_reason: str | None
    shop_number: str | None

    @property
    def paid(self) -> bool:
        return self.status == "captured"


@dataclass(frozen=True, slots=True)
class Webhook:
    event_id: str
    payload: Mapping[str, Any]

    @property
    def payment(self) -> Mapping[str, Any]:
        entity: Mapping[str, Any] = self.payload["payload"]["payment"]["entity"]
        return entity


class ShopTools(Protocol):
    def create_link(
        self,
        *,
        reference: str,
        payment_id: str,
        amount_minor: int,
        expires_at: float,
        contact: str | None,
        notes: Mapping[str, str],
        description: str,
    ) -> LinkView: ...

    def find_link(self, reference: str) -> LinkView | None: ...

    def fetch_link(self, link_id: str) -> LinkView: ...

    def cancel_link(self, link_id: str) -> LinkView: ...

    def send_message(self, link_id: str) -> None: ...

    def order_payments(self, order_id: str) -> tuple[PaymentView, ...]: ...

    def contact_of(self, payment_id: str) -> str | None: ...

    def contact_allowed(self, payment_id: str) -> bool: ...

    def method_in_outage(self) -> str | None: ...

    def person_works(self, payment_id: str, task: str, minutes: float) -> None: ...

    def refund_double_payment(self, payment_id: str) -> None: ...


class Approach(Protocol):
    name: str

    async def start(self, tools: ShopTools) -> None: ...

    async def webhook(self, webhook: Webhook, now: float) -> None: ...

    async def tick(self, now: float) -> None: ...

    async def finish(self) -> None: ...
