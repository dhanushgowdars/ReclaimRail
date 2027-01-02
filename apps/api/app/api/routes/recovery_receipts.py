"""Receipts of whole recoveries: read them and check them. Nothing here writes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import ShopQuery, require_reviewer_access
from app.api.routes.customer_messages import signed_shop_body
from app.core.database import get_database_session
from app.db.models.recovery_receipt import RecoveryReceipt
from app.services.blind_messages import receipt_waits
from app.services.evidence_origin import EvidenceOrigin, load_origins
from app.services.recovery_receipt_document import (
    CheckResult,
    ReceiptKind,
    ReceiptStage,
    ReceiptStatus,
)
from app.services.recovery_receipt_service import (
    LISTED,
    ReceiptVerification,
    count_receipts,
    list_receipts,
    load_receipt,
    subjects_of_receipts,
    verify_receipt,
)
from app.services.shop_order_numbers import ShopNumbers, load_shop_numbers

DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]
MAXIMUM_LIMIT = 100
MAXIMUM_OFFSET = 10_000
SHA256 = "^[0-9a-fA-F]{64}$"
TRUST_BOUNDARY = (
    "The check finds a change of this receipt, of the records it binds and of the audit chain. "
    "It cannot find a change by someone who can rewrite the whole database, hashes included. "
    "Only a hash that was kept outside of it can: send it as expected_sha256."
)

router = APIRouter(
    prefix="/recovery/dashboard/receipts",
    tags=["recovery-receipts"],
    dependencies=[Depends(require_reviewer_access)],
)
merchant_receipts_router = APIRouter(prefix="/merchant", tags=["recovery-receipts"])


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ReceiptSummary(ResponseModel):
    id: UUID
    receipt_number: int
    purchase_id: UUID | None
    recovery_case_id: UUID | None
    kind: ReceiptKind
    # "closed" is not the last word: a late payment or a refund leads to a new receipt.
    stage: ReceiptStage
    missing: list[str]
    schema_version: str
    document_sha256: str
    previous_receipt_sha256: str | None
    issued_at: datetime
    # None: this is the newest version.
    superseded_at: datetime | None


class ReceiptListResponse(BaseModel):
    # Without a receipt nothing can be checked. It does not mean that something was changed.
    status: ReceiptStatus | None
    reason: str | None
    receipts: list[ReceiptSummary]


class ReceiptListItem(ReceiptSummary):
    """One line of a list for reviewers. The receipt itself holds none of these words."""

    account_id: str | None
    # What the case or the purchase is about, as the receipt says it. Not money that came back.
    # Null, like the rest, where the receipt had to leave its records out.
    amount_minor: int | None
    currency: str | None
    # From our records as they are now, not from the receipt.
    order_number: str | None
    evidence_kind: EvidenceOrigin


class ReceiptPageResponse(BaseModel):
    status: ReceiptStatus | None
    reason: str | None
    receipts: list[ReceiptListItem]
    total_count: int = Field(ge=0)
    limit: int = Field(ge=1, le=MAXIMUM_LIMIT)
    offset: int = Field(ge=0, le=MAXIMUM_OFFSET)


class ReceiptResponse(ReceiptSummary):
    document: dict[str, object]


class CheckResponse(ResponseModel):
    name: str
    result: CheckResult
    details: list[str]


class VerificationResponse(BaseModel):
    receipt_id: UUID
    document_sha256: str
    status: ReceiptStatus
    integrity: ReceiptStatus
    stage: ReceiptStage
    newest_version: bool
    checks: list[CheckResponse]
    missing: list[str]
    compared_with_outside_hash: bool
    trust_boundary: str = TRUST_BOUNDARY


def _listed(receipts: tuple[RecoveryReceipt, ...]) -> ReceiptListResponse:
    return ReceiptListResponse(
        status=None if receipts else ReceiptStatus.INCOMPLETE,
        reason=None if receipts else "no_receipt_was_issued",
        receipts=[ReceiptSummary.model_validate(item) for item in receipts],
    )


def _item(receipt: RecoveryReceipt, shop: ShopNumbers, origin: EvidenceOrigin) -> ReceiptListItem:
    sections = receipt.document.get("sections")
    subject = sections.get("subject") if isinstance(sections, dict) else None
    # Without its records nobody can say which shop they belong to. Then nothing of them is shown.
    said = subject if isinstance(subject, dict) and subject.get("evidence_shown") else {}
    same_shop = bool(said) and shop.account_id == receipt.account_id
    return ReceiptListItem(
        **ReceiptSummary.model_validate(receipt).model_dump(),
        account_id=receipt.account_id,
        amount_minor=said.get("amount_minor"),
        currency=said.get("currency"),
        order_number=shop.numbers[0] if same_shop and shop.numbers else None,
        evidence_kind=origin if said else EvidenceOrigin.UNKNOWN,
    )


def _verified(receipt: RecoveryReceipt, result: ReceiptVerification) -> VerificationResponse:
    return VerificationResponse(
        receipt_id=receipt.id,
        document_sha256=receipt.document_sha256,
        status=result.status,
        integrity=result.integrity,
        stage=ReceiptStage(receipt.stage),
        newest_version=receipt.superseded_at is None,
        checks=[CheckResponse.model_validate(check) for check in result.checks],
        missing=list(result.missing),
        compared_with_outside_hash=result.compared_with_outside_hash,
    )


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Receipt not found")


async def _wait_for_the_decision(session: AsyncSession, receipt: RecoveryReceipt) -> None:
    """A receipt with a part left out could not be checked. So it waits as a whole."""
    if await receipt_waits(session, receipt.id):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "A person decides first about a message of this purchase. Then the receipt is shown",
        )


@router.get(
    "",
    response_model=ReceiptPageResponse,
    summary="List every version of the receipt of one case or purchase, or the newest version of "
    "each receipt of one shop",
    description="Do not add up the amounts: after two orders were joined, a shop has two receipts "
    "of one purchase. Totals stand in the summary of the dashboard.",
)
async def get_receipts(
    session: DatabaseSessionDependency,
    recovery_case_id: Annotated[UUID | None, Query()] = None,
    purchase_id: Annotated[UUID | None, Query()] = None,
    account_id: ShopQuery = None,
    limit: Annotated[int, Query(ge=1, le=MAXIMUM_LIMIT)] = LISTED,
    offset: Annotated[int, Query(ge=0, le=MAXIMUM_OFFSET)] = 0,
) -> ReceiptPageResponse:
    if recovery_case_id is not None and purchase_id is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Name either a case or a purchase"
        )
    if recovery_case_id is None and purchase_id is None and account_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Name a case, a purchase or the account_id of a shop",
        )
    receipts = await list_receipts(
        session,
        recovery_case_id=recovery_case_id,
        purchase_id=purchase_id,
        account_id=account_id,
        limit=limit,
        offset=offset,
    )
    total_count = await count_receipts(
        session,
        recovery_case_id=recovery_case_id,
        purchase_id=purchase_id,
        account_id=account_id,
    )
    subjects = subjects_of_receipts([item.id for item in receipts])
    shops = await load_shop_numbers(session, subjects)
    origins = await load_origins(session, subjects)
    return ReceiptPageResponse(
        status=None if total_count else ReceiptStatus.INCOMPLETE,
        reason=None if total_count else "no_receipt_was_issued",
        receipts=[
            _item(
                receipt,
                shops.get(receipt.id, ShopNumbers()),
                origins.get(receipt.id, EvidenceOrigin.UNKNOWN),
            )
            for receipt in receipts
        ],
        total_count=total_count,
        limit=limit,
        offset=offset,
    )


@router.get("/{receipt_id}", response_model=ReceiptResponse, summary="Read one receipt")
async def get_receipt(receipt_id: UUID, session: DatabaseSessionDependency) -> ReceiptResponse:
    receipt = await load_receipt(session, receipt_id=receipt_id)
    if receipt is None:
        raise _not_found()
    await _wait_for_the_decision(session, receipt)
    return ReceiptResponse.model_validate(receipt)


@router.get(
    "/{receipt_id}/verification",
    response_model=VerificationResponse,
    summary="Check a receipt against its hashes, the audit chain and the stored evidence",
)
async def get_verification(
    receipt_id: UUID,
    session: DatabaseSessionDependency,
    expected_sha256: Annotated[str | None, Query(pattern=SHA256)] = None,
) -> VerificationResponse:
    receipt = await load_receipt(session, receipt_id=receipt_id)
    if receipt is None:
        raise _not_found()
    await _wait_for_the_decision(session, receipt)
    return _verified(
        receipt, await verify_receipt(session, receipt, expected_sha256=expected_sha256)
    )


class ShopReceiptQuestion(BaseModel):
    """What a shop asks about: the receipts of one of its orders, or one receipt."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(pattern="^recovery_receipts$")
    order_id: str | None = Field(default=None, min_length=1, max_length=128)
    receipt_id: UUID | None = None
    expected_sha256: str | None = Field(default=None, pattern=SHA256)

    @model_validator(mode="after")
    def one_subject(self) -> ShopReceiptQuestion:
        if (self.order_id is None) == (self.receipt_id is None):
            raise ValueError("Name either an order or a receipt")
        if self.expected_sha256 is not None and self.receipt_id is None:
            raise ValueError("A hash belongs to one receipt")
        return self


class ShopReceiptResponse(BaseModel):
    receipt: ReceiptResponse
    verification: VerificationResponse


@merchant_receipts_router.post(
    "/recovery-receipts/query",
    response_model=ReceiptListResponse | ShopReceiptResponse,
    summary="A shop reads and checks the receipts of its own purchases. Nothing is changed",
)
async def ask_for_receipts(
    signed: Annotated[tuple[str, bytes], Depends(signed_shop_body)],
    session: DatabaseSessionDependency,
) -> ReceiptListResponse | ShopReceiptResponse:
    """The signature covers the body, so the question is in the body and not in the address."""
    account_id, body = signed
    try:
        asked = ShopReceiptQuestion.model_validate_json(body)
    except ValidationError as error:
        # Pydantic repeats the input in its errors. Only the field names are given back.
        fields = sorted({".".join(map(str, item["loc"])) or "body" for item in error.errors()})
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Not a valid question: {', '.join(fields)}"[:300],
        ) from None
    if asked.receipt_id is None:
        return _listed(await list_receipts(session, order_id=asked.order_id, account_id=account_id))
    receipt = await load_receipt(session, receipt_id=asked.receipt_id, account_id=account_id)
    if receipt is None:
        raise _not_found()
    await _wait_for_the_decision(session, receipt)
    result = await verify_receipt(session, receipt, expected_sha256=asked.expected_sha256)
    return ShopReceiptResponse(
        receipt=ReceiptResponse.model_validate(receipt), verification=_verified(receipt, result)
    )
