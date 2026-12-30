"""The two signed requests of a shop about the letter to its customer (contracts, section 36).

POST /merchant/delivery-permission: may the letter leave now? Our answer is signed as well, good
for one question and for a minute at most. No answer is no permission.
POST /merchant/delivery-outcome: what became of the letter.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.routes.collect_guard import wrong_fields
from app.api.routes.customer_messages import (
    DatabaseSessionDependency,
    SettingsDependency,
    signed_shop_body,
)
from app.core.database import get_session_factory
from app.domain.recovery.shop_letters import (
    OutcomeReceipt,
    OutcomeReport,
    PermissionAnswer,
    PermissionQuestion,
    permission_signature,
)
from app.domain.recovery.shop_messages import SIGNATURE_HEADER, TIMESTAMP_HEADER
from app.services.contact_permission_service import contact_key
from app.services.original_order_service import original_order_rules
from app.services.shop_letter_service import LetterDesk, take_outcome

merchant_letters_router = APIRouter(prefix="/merchant", tags=["merchant"])
Signed = Annotated[tuple[str, bytes], Depends(signed_shop_body)]
# The same words for an unknown event and for one of another shop.
UNKNOWN = "No message with this event was sent to this shop"


def get_letter_desk(
    settings: SettingsDependency,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> LetterDesk:
    rules = original_order_rules(settings)
    if rules is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Recovery on the original order is switched off"
        )
    return LetterDesk(sessions, rules, settings.contact_hours, contact_key(settings))


def get_clock() -> Callable[[], datetime]:
    return lambda: datetime.now(UTC)


Clock = Annotated[Callable[[], datetime], Depends(get_clock)]


@merchant_letters_router.post(
    "/delivery-permission",
    response_model=PermissionAnswer,
    summary="May the letter for this message leave now? Asking changes nothing",
)
async def may_the_letter_leave(
    signed: Signed, desk: Annotated[LetterDesk, Depends(get_letter_desk)], clock: Clock
) -> Response:
    account_id, body = signed
    try:
        question = PermissionQuestion.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Not a valid question: {wrong_fields(error, PermissionQuestion)}",
        ) from None
    answer = await desk.may_write(question, account_id=account_id, clock=clock)
    if answer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN)
    content = answer.model_dump_json().encode()
    timestamp = str(int(answer.answered_at.timestamp()))
    return Response(
        content,
        media_type="application/json",
        headers={
            TIMESTAMP_HEADER: timestamp,
            SIGNATURE_HEADER: permission_signature(
                desk.rules.shop_secret,
                account_id=account_id,
                question_id=answer.question_id,
                timestamp=timestamp,
                body=content,
            ),
        },
    )


@merchant_letters_router.post(
    "/delivery-outcome",
    response_model=OutcomeReceipt,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Report whether the letter for this message was written",
)
async def receive_outcome(
    signed: Signed, response: Response, session: DatabaseSessionDependency, clock: Clock
) -> OutcomeReceipt:
    account_id, body = signed
    try:
        report = OutcomeReport.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Not a valid report: {wrong_fields(error, OutcomeReport)}",
        ) from None
    # Committed also after a contradiction: that the shop said both must stay on record.
    async with session.begin():
        receipt = await take_outcome(session, report, account_id=account_id, now=clock())
    if receipt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN)
    if receipt.status != "accepted":
        response.status_code = (
            status.HTTP_200_OK if receipt.status == "already_known" else status.HTTP_409_CONFLICT
        )
    return receipt
