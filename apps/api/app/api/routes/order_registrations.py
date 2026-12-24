"""Orders a shop registers before checkout: a signed entry, and a list for a person."""

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import require_reviewer_access
from app.api.routes.customer_messages import signed_shop_body
from app.api.routes.recovery_approvals import OperatorTokenHeader, require_operator_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.services.order_registration_service import (
    OrderToRegister,
    RegistrationConflictError,
    RegistrationDecision,
    RegistrationDisposition,
    decide_order_registration,
    list_order_registrations,
    register_order,
)

DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]

merchant_orders_router = APIRouter(prefix="/merchant", tags=["order-registrations"])
order_operator_router = APIRouter(
    prefix="/recovery/order-registrations", tags=["order-registrations"]
)


class OrderRegistrationReceipt(BaseModel):
    """What happened to the report. It says nothing about payment."""

    result: RegistrationDisposition
    registration_id: UUID
    # pending: Razorpay was not asked yet. verified: the order exists as reported.
    status: str
    waits_for_person: bool
    reason: str | None


@merchant_orders_router.post(
    "/orders",
    response_model=OrderRegistrationReceipt,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Say which purchase a new Razorpay order belongs to, before checkout opens",
    responses={
        status.HTTP_200_OK: {"description": "Already registered with the same content"},
        status.HTTP_409_CONFLICT: {
            "model": OrderRegistrationReceipt,
            "description": "Registered before with other content. The first report stays",
        },
    },
)
async def receive_order_registration(
    signed: Annotated[tuple[str, bytes], Depends(signed_shop_body)],
    response: Response,
    session: DatabaseSessionDependency,
) -> OrderRegistrationReceipt:
    account_id, body = signed
    try:
        order = OrderToRegister.model_validate_json(body)
    except ValidationError as error:
        # Pydantic repeats the input in its errors. Only the field names are given back.
        fields = sorted({".".join(map(str, item["loc"])) or "body" for item in error.errors()})
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Not a valid order: {', '.join(fields)}"[:300],
        ) from None
    async with session.begin():
        receipt = await register_order(
            session, account_id=account_id, order=order, received_at=datetime.now(UTC)
        )
    if receipt.disposition is RegistrationDisposition.ALREADY_REGISTERED:
        response.status_code = status.HTTP_200_OK
    elif receipt.disposition is RegistrationDisposition.CONFLICT:
        response.status_code = status.HTTP_409_CONFLICT
    return OrderRegistrationReceipt(
        result=receipt.disposition,
        registration_id=receipt.registration_id,
        status=receipt.status,
        waits_for_person=receipt.needs_person,
        reason=receipt.reason,
    )


class OrderRegistrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: str
    provider_order_id: str
    merchant_reference: str
    amount_minor: int
    currency: str
    status: str
    review_reason: str | None
    review_opened_at: datetime | None
    reviewed_at: datetime | None
    reviewed_by: str | None
    other_claims: list[dict[str, Any]]
    registered_at: datetime
    verified_at: datetime | None
    payments_checked_at: datetime | None
    next_check_at: datetime | None
    last_checked_at: datetime | None
    attempt_count: int
    check_problem: str | None


class OrderRegistrationListResponse(BaseModel):
    registrations: list[OrderRegistrationResponse]


@order_operator_router.get(
    "",
    response_model=OrderRegistrationListResponse,
    summary="List registered orders, by default those waiting for a person",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_order_registrations(
    session: DatabaseSessionDependency,
    needs_person_only: bool = True,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> OrderRegistrationListResponse:
    return OrderRegistrationListResponse(
        registrations=[
            OrderRegistrationResponse.model_validate(item)
            for item in await list_order_registrations(
                session, needs_person_only=needs_person_only, limit=limit
            )
        ],
    )


class DecideOrderRegistrationRequest(BaseModel):
    decision: RegistrationDecision
    operator_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


@order_operator_router.post(
    "/{registration_id}/decision",
    response_model=OrderRegistrationResponse,
    summary="Record what a person decided about a registered order. It never marks it paid",
)
async def decide_registration(
    registration_id: UUID,
    request: DecideOrderRegistrationRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> OrderRegistrationResponse:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            registration = await decide_order_registration(
                session,
                registration_id=registration_id,
                decision=request.decision,
                operator_id=request.operator_id,
                reason=request.reason,
                decided_at=datetime.now(UTC),
            )
            return OrderRegistrationResponse.model_validate(registration)
    except LookupError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Registered order not found"
        ) from error
    except RegistrationConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
