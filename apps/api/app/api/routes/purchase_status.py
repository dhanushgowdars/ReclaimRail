"""POST /merchant/purchase-status: a shop says that a purchase ended or has another amount.

It is no address for payments. A report can stop and hold back, never allow or settle anything.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from app.api.routes.customer_messages import DatabaseSessionDependency, signed_shop_body
from app.services.order_registration_service import judge_again_with_new_amount
from app.services.purchase_ending_service import (
    HTTP_STATUS,
    NotAReportError,
    PurchaseKey,
    purchase_is_known,
    read_report,
    take_report,
)
from app.services.purchase_report_store import StoredReports

merchant_status_router = APIRouter(prefix="/merchant", tags=["merchant"])


class PurchaseStatusReceipt(BaseModel):
    status: Literal["accepted", "already_known", "conflict", "too_many"]
    # What all reports together say: the end that counts, if there is one.
    ended: str | None
    # False: we know no order with this number yet. A wrong number would stop nothing.
    purchase_known: bool


@merchant_status_router.post(
    "/purchase-status",
    response_model=PurchaseStatusReceipt,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Report that a purchase was cancelled, ran out, was replaced or has another amount",
)
async def receive_purchase_status(
    signed: Annotated[tuple[str, bytes], Depends(signed_shop_body)],
    response: Response,
    session: DatabaseSessionDependency,
) -> PurchaseStatusReceipt:
    account_id, body = signed
    try:
        report = read_report(body)
    except NotAReportError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    # Committed also after a contradiction: that the shop said both must stay on record.
    async with session.begin():
        receipt = await take_report(
            StoredReports(session),
            account_id=account_id,
            report=report,
            received_at=datetime.now(UTC),
        )
        said = receipt.standing
        if (
            said.ended is None
            and not said.amount_unclear
            and said.amount_minor is not None
            and said.currency is not None
        ):
            await judge_again_with_new_amount(
                session,
                PurchaseKey(account_id, report.purchase_number),
                amount_minor=said.amount_minor,
                currency=said.currency,
                now=datetime.now(UTC),
            )
        known = await purchase_is_known(session, PurchaseKey(account_id, report.purchase_number))
    response.status_code = HTTP_STATUS[receipt.disposition]
    return PurchaseStatusReceipt(
        status=receipt.disposition.value,
        ended=receipt.standing.ended.value if receipt.standing.ended is not None else None,
        purchase_known=known,
    )
