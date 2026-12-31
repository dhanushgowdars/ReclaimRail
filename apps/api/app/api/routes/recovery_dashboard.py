import re
from dataclasses import fields
from datetime import UTC, datetime
from typing import Annotated, Final, Literal, TypedDict
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import ShopQuery, require_reviewer_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.services.evidence_origin import (
    EvidenceOrigin,
    load_origins,
    subjects_of_cases,
    together,
)
from app.services.recovery_case_queue_service import (
    DEFAULT_QUEUE_STATUSES,
    MAX_QUEUE_LIMIT,
    MAX_QUEUE_OFFSET,
    RecoveryCaseQueueFilters,
    RecoveryCaseQueueItem,
    load_recovery_case_queue,
)
from app.services.recovery_dashboard_service import (
    ONLY_KNOWN_FOR_NOW,
    LedgerEntryType,
    Period,
    list_ledger_purchases,
    load_ledger_evidence,
    load_recovery_dashboard_summary,
)
from app.services.shop_order_numbers import (
    MAXIMUM_SEARCH_LENGTH,
    ShopNumbers,
    load_shop_numbers,
)

SettingsDependency = Annotated[Settings, Depends(get_settings)]
DatabaseSessionDependency = Annotated[
    AsyncSession,
    Depends(get_database_session),
]
CurrencyQuery = Annotated[
    str | None,
    Query(
        min_length=3,
        max_length=3,
        pattern=r"^[A-Za-z]{3}$",
    ),
]
QueueLimitQuery = Annotated[
    int,
    Query(
        ge=1,
        le=MAX_QUEUE_LIMIT,
    ),
]
QueueOffsetQuery = Annotated[
    int,
    Query(
        ge=0,
        le=MAX_QUEUE_OFFSET,
    ),
]


def written_as_a_date(value: object) -> object:
    """A bare number would be read as seconds in UTC, without anybody having named a zone."""
    if isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise ValueError("Write a date and a time with a time zone")
    return value


PeriodQuery = Annotated[
    AwareDatetime | None,
    BeforeValidator(written_as_a_date),
    Query(description="With a time zone. The period begins at since and ends before until"),
]
RecoveryCaseStatusQuery = Annotated[
    list[str] | None,
    Query(alias="status"),
]

router = APIRouter(
    prefix="/recovery/dashboard",
    tags=["recovery-dashboard"],
    dependencies=[Depends(require_reviewer_access)],
)


ONLY_FOR_NOW: Final = "only_known_for_now"


def asked_period(since: datetime | None, until: datetime | None) -> Period | None:
    if since is None and until is None:
        return None
    try:
        return Period(since, until)
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error


class PeriodResponse(BaseModel):
    """The period that was asked for. All three are null without one."""

    since: datetime | None = None
    until: datetime | None = None
    period_basis: Literal["first_ledger_entry"] | None = Field(
        default=None,
        description="A purchase belongs to the period in which the ledger first recorded the "
        "result. Amounts and counts are the ones known now, so an old period can still change: a "
        "later refund lowers the amount, a full refund takes the purchase out, and so does a "
        "second payment for as long as nobody has settled it",
    )


class AnsweredPeriod(TypedDict, total=False):
    since: datetime | None
    until: datetime | None
    period_basis: Literal["first_ledger_entry"]


def answered_period(period: Period | None) -> AnsweredPeriod:
    if period is None:
        return {}
    return {"since": period.since, "until": period.until, "period_basis": "first_ledger_entry"}


class EvidenceOfTotalResponse(BaseModel):
    # None: no purchase is in this total.
    evidence_kind: EvidenceOrigin | None
    purchases: dict[EvidenceOrigin, int]


class RecoveryDashboardSummaryResponse(PeriodResponse):
    currency: str = Field(min_length=3, max_length=3)
    revenue_at_risk_minor: int | None = Field(ge=0)
    verified_recovered_minor: int = Field(ge=0)
    duplicate_collection_prevented_minor: int = Field(
        ge=0,
        description="Amount of recovery links withdrawn after the customer had already paid",
    )
    link_withdrawn_count: int = Field(ge=0)
    possible_double_payment_minor: int | None = Field(ge=0)
    possible_double_payment_count: int | None = Field(ge=0)
    active_incident_revenue_at_risk_minor: int | None = Field(ge=0)
    active_case_count: int | None = Field(ge=0)
    recovered_case_count: int = Field(ge=0)
    pending_outcome_count: int | None = Field(ge=0)
    paid_while_address_open_minor: int = Field(
        ge=0,
        description="Paid on the original order while our address was open, without its report. "
        "It is no part of the verified recovered amount",
    )
    paid_while_address_open_count: int = Field(ge=0)
    open_incident_count: int | None = Field(ge=0)
    generated_at: datetime
    not_available: dict[str, Literal["only_known_for_now"]] = Field(
        default_factory=dict,
        description="Figures that are null, and why. Only with a period",
    )
    evidence_kind: EvidenceOrigin | None = Field(
        default=None,
        description="Origin of the payments behind all totals together. Null without a purchase. "
        "provider_events means that Razorpay reported them, in Test Mode or live",
    )
    evidence: dict[LedgerEntryType, EvidenceOfTotalResponse] = Field(default_factory=dict)


class RecoveryCaseQueueItemResponse(BaseModel):
    recovery_case_id: UUID
    status: str
    amount_minor: int = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    payment_method: str | None
    source_incident_id: UUID | None
    recovery_attempt_count: int = Field(ge=0)
    next_action_at: datetime | None
    late_authorization_detected_at: datetime | None
    opened_at: datetime
    closed_at: datetime | None
    updated_at: datetime
    latest_action_type: str | None
    latest_action_status: str | None
    latest_action_policy_outcome: str | None
    latest_approval_status: str | None
    latest_approval_reason: str | None
    latest_approval_decision_reason: str | None
    latest_approval_decided_at: datetime | None
    latest_approval_decided_by: str | None
    outcome_status: str | None
    account_id: str | None = None
    # The number of the purchase itself. Without one, the first that the shop or a payment named.
    order_number: str | None = None
    # All of them. A search finds the case by each.
    order_numbers: list[str] = Field(default_factory=list)
    evidence_kind: EvidenceOrigin = EvidenceOrigin.UNKNOWN


class RecoveryCaseQueueResponse(BaseModel):
    items: list[RecoveryCaseQueueItemResponse]
    total_count: int = Field(ge=0)
    limit: int = Field(ge=1, le=MAX_QUEUE_LIMIT)
    offset: int = Field(ge=0, le=MAX_QUEUE_OFFSET)


@router.get(
    "/summary",
    response_model=RecoveryDashboardSummaryResponse,
    summary="Read verified merchant recovery metrics",
)
async def get_recovery_dashboard_summary(
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    currency: CurrencyQuery = None,
    since: PeriodQuery = None,
    until: PeriodQuery = None,
) -> RecoveryDashboardSummaryResponse:
    period = asked_period(since, until)
    summary = await load_recovery_dashboard_summary(
        session,
        currency=currency or settings.incident_currency,
        period=period,
    )
    evidence = await load_ledger_evidence(session, currency=summary.currency, period=period)

    return RecoveryDashboardSummaryResponse(
        currency=summary.currency,
        revenue_at_risk_minor=summary.revenue_at_risk_minor,
        verified_recovered_minor=summary.verified_recovered_minor,
        duplicate_collection_prevented_minor=(summary.duplicate_collection_prevented_minor),
        link_withdrawn_count=summary.link_withdrawn_count,
        possible_double_payment_minor=summary.possible_double_payment_minor,
        possible_double_payment_count=summary.possible_double_payment_count,
        active_incident_revenue_at_risk_minor=(summary.active_incident_revenue_at_risk_minor),
        active_case_count=summary.active_case_count,
        recovered_case_count=summary.recovered_case_count,
        pending_outcome_count=summary.pending_outcome_count,
        paid_while_address_open_minor=summary.paid_while_address_open_minor,
        paid_while_address_open_count=summary.paid_while_address_open_count,
        open_incident_count=summary.open_incident_count,
        generated_at=datetime.now(UTC),
        not_available={
            item.name: ONLY_FOR_NOW
            for item in fields(summary)
            if getattr(summary, item.name) is None
        },
        evidence_kind=together(origin for counted in evidence.values() for origin in counted),
        evidence={
            entry: EvidenceOfTotalResponse(evidence_kind=together(counted), purchases=counted)
            for entry, counted in evidence.items()
        },
        **answered_period(period),
    )


class LedgerPurchaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    purchase_id: UUID
    purchase_reference: str | None
    recovery_case_id: UUID | None
    amount_minor: int = Field(gt=0)
    occurred_at: datetime
    paid_payment_id: str | None
    extra_payment_id: str | None
    # Decides the period. Null for what is only known for now. occurred_at moves with a refund.
    first_recorded_at: datetime | None
    evidence_kind: EvidenceOrigin


class LedgerPurchaseListResponse(PeriodResponse):
    entry: LedgerEntryType
    items: list[LedgerPurchaseResponse]


@router.get(
    "/ledger",
    response_model=LedgerPurchaseListResponse,
    summary="List the purchases behind one dashboard total",
)
async def get_ledger_purchases(
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    entry: LedgerEntryType,
    currency: CurrencyQuery = None,
    limit: QueueLimitQuery = 25,
    offset: QueueOffsetQuery = 0,
    since: PeriodQuery = None,
    until: PeriodQuery = None,
) -> LedgerPurchaseListResponse:
    period = asked_period(since, until)
    if period is not None and entry in ONLY_KNOWN_FOR_NOW:
        # An empty list would say that there was nothing.
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{entry.value} is only known for now and not for a period",
        )
    purchases = await list_ledger_purchases(
        session,
        currency=currency or settings.incident_currency,
        entry=entry,
        limit=limit,
        offset=offset,
        period=period,
    )
    return LedgerPurchaseListResponse(
        entry=entry,
        items=[LedgerPurchaseResponse.model_validate(item) for item in purchases],
        **answered_period(period),
    )


def to_recovery_case_queue_item_response(
    item: RecoveryCaseQueueItem,
    shop: ShopNumbers,
    origin: EvidenceOrigin,
) -> RecoveryCaseQueueItemResponse:
    return RecoveryCaseQueueItemResponse(
        recovery_case_id=item.recovery_case_id,
        status=item.status,
        amount_minor=item.amount_minor,
        currency=item.currency,
        payment_method=item.payment_method,
        source_incident_id=item.source_incident_id,
        recovery_attempt_count=item.recovery_attempt_count,
        next_action_at=item.next_action_at,
        late_authorization_detected_at=item.late_authorization_detected_at,
        opened_at=item.opened_at,
        closed_at=item.closed_at,
        updated_at=item.updated_at,
        latest_action_type=item.latest_action_type,
        latest_action_status=item.latest_action_status,
        latest_action_policy_outcome=item.latest_action_policy_outcome,
        latest_approval_status=item.latest_approval_status,
        latest_approval_reason=item.latest_approval_reason,
        latest_approval_decision_reason=item.latest_approval_decision_reason,
        latest_approval_decided_at=item.latest_approval_decided_at,
        latest_approval_decided_by=item.latest_approval_decided_by,
        outcome_status=item.outcome_status,
        account_id=shop.account_id,
        order_number=shop.numbers[0] if shop.numbers else None,
        order_numbers=list(shop.numbers),
        evidence_kind=origin,
    )


@router.get(
    "/cases",
    response_model=RecoveryCaseQueueResponse,
    summary="List bounded recovery cases for merchant operations",
)
async def list_recovery_cases(
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    currency: CurrencyQuery = None,
    status_filters: RecoveryCaseStatusQuery = None,
    source_incident_id: UUID | None = None,
    account_id: ShopQuery = None,
    order_number: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=MAXIMUM_SEARCH_LENGTH,
            description="The beginning of one of the shop's order numbers, in any case",
        ),
    ] = None,
    limit: QueueLimitQuery = 25,
    offset: QueueOffsetQuery = 0,
) -> RecoveryCaseQueueResponse:
    try:
        filters = RecoveryCaseQueueFilters(
            currency=currency or settings.incident_currency,
            statuses=(
                tuple(status_filters) if status_filters is not None else DEFAULT_QUEUE_STATUSES
            ),
            source_incident_id=source_incident_id,
            account_id=account_id,
            order_number=order_number,
            limit=limit,
            offset=offset,
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error

    page = await load_recovery_case_queue(
        session,
        filters=filters,
    )

    cases = subjects_of_cases([item.recovery_case_id for item in page.items])
    shops = await load_shop_numbers(session, cases)
    origins = await load_origins(session, cases)

    return RecoveryCaseQueueResponse(
        items=[
            to_recovery_case_queue_item_response(
                item,
                shops.get(item.recovery_case_id, ShopNumbers()),
                origins.get(item.recovery_case_id, EvidenceOrigin.UNKNOWN),
            )
            for item in page.items
        ],
        total_count=page.total_count,
        limit=page.limit,
        offset=page.offset,
    )
