"""The second calculation of the money for one shop. It only reads (docs/contracts.md, 46)."""

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.reviewer_access import require_reviewer_access
from app.core.database import get_session_factory
from app.reconciliation import LIMIT, Verdict, as_report, check_page, check_purchase, read_only

router = APIRouter(prefix="/recovery", tags=["money-check"])
SessionFactoryDependency = Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)]


class MoneyCheckResponse(BaseModel):
    """What the raw events say about the money, beside what is stored. The page is Stage 4."""

    account_id: str
    checked_at: datetime
    # What this check can never see.
    limit: str
    # How many purchases of this page have each verdict.
    verdicts: dict[Verdict, int]
    checks: list[dict[str, Any]]
    # Ask again with this as ``after`` for the next purchases.
    next_after: UUID | None


@router.get(
    "/money-check",
    response_model=MoneyCheckResponse,
    summary="Calculate the money of a shop's purchases again, from the stored raw events alone",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_money_check(
    sessions: SessionFactoryDependency,
    account_id: Annotated[str, Query(min_length=1, max_length=128)],
    purchase_id: UUID | None = None,
    after: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> MoneyCheckResponse:
    now, next_after = datetime.now(UTC), None
    async with read_only(sessions) as connection:
        if purchase_id is None:
            page = await check_page(
                connection, checked_at=now, account_id=account_id, after=after, size=limit
            )
            checks, next_after = page.checks, page.next_after
        else:
            found = await check_purchase(connection, purchase_id, checked_at=now)
            if found is None or found.account_id != account_id:
                # The purchase of another shop is not even confirmed to exist.
                raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such purchase")
            checks = (found,)
    return MoneyCheckResponse(
        account_id=account_id,
        checked_at=now,
        limit=LIMIT,
        verdicts={
            verdict: sum(check.verdict is verdict for check in checks) for verdict in Verdict
        },
        checks=[as_report(check) for check in checks],
        next_after=next_after,
    )
