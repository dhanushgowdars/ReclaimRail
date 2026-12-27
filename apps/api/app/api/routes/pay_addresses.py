"""What the page of a customer asks: may I pay here now, and "Checkout says I have paid".

Both are POST with the secret part of the address in the body, so it stands in no access log and
a preview robot that only reads the page opens nothing.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import get_session_factory
from app.domain.recovery.original_order import AddressPage
from app.integrations.razorpay.orders import create_razorpay_order_provider
from app.services.original_order_address import AddressDesk
from app.services.original_order_service import original_order_rules
from app.services.pre_contact_check import PreContactProviders

router = APIRouter(prefix="/pay-addresses", tags=["pay-addresses"])

NOT_AVAILABLE = "Paying on the original order is switched off"


class _Question(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    # Any text is allowed: a wrong one gets the same answer as an unknown one.
    token: str = Field(min_length=1, max_length=200, repr=False)


class CheckoutAnswer(_Question):
    """The names are those of Razorpay Checkout. Its order ID is not taken from the browser."""

    razorpay_payment_id: str = Field(pattern=r"^pay_[A-Za-z0-9_]{1,100}$")
    razorpay_signature: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)


def utc_clock() -> Callable[[], datetime]:
    return lambda: datetime.now(UTC)


def address_desk(
    settings: Annotated[Settings, Depends(get_settings)],
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> AddressDesk:
    rules = original_order_rules(settings)
    if rules is None or settings.razorpay_key_id is None or settings.razorpay_key_secret is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_AVAILABLE)
    return AddressDesk(
        session_factory=sessions,
        rules=rules,
        key_id=settings.razorpay_key_id.get_secret_value().strip(),
        key_secret=settings.razorpay_key_secret.get_secret_value().strip(),
    )


def order_readers(settings: Annotated[Settings, Depends(get_settings)]) -> PreContactProviders:
    orders = create_razorpay_order_provider(settings)
    if orders is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_AVAILABLE)
    return PreContactProviders(links=None, orders=orders)


DeskDependency = Annotated[AddressDesk, Depends(address_desk)]
ClockDependency = Annotated[Callable[[], datetime], Depends(utc_clock)]


@router.post("/open", response_model=AddressPage, summary="Ask whether paying here is safe now")
async def open_address(
    question: _Question,
    response: Response,
    desk: DeskDependency,
    providers: Annotated[PreContactProviders, Depends(order_readers)],
    clock: ClockDependency,
) -> AddressPage:
    response.headers["Cache-Control"] = "no-store"
    return await desk.open(question.token, providers=providers, clock=clock)


@router.post(
    "/report", response_model=AddressPage, summary="Take the signed answer of Razorpay Checkout"
)
async def report_payment(
    answer: CheckoutAnswer, response: Response, desk: DeskDependency, clock: ClockDependency
) -> AddressPage:
    response.headers["Cache-Control"] = "no-store"
    page = await desk.report(
        answer.token,
        payment_id=answer.razorpay_payment_id,
        signature=answer.razorpay_signature,
        now=clock(),
    )
    if page is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Not a valid answer of Razorpay Checkout")
    return page
