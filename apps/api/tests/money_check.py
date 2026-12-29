"""The second calculation of the money, asked by the stories, replays and runs of other tests."""

from collections.abc import Iterable
from datetime import timedelta

from app.reconciliation import Finding, PurchaseCheck, Verdict, check_page, read_only
from tests.test_purchase_recovery_integration import Shop, at


async def money_of(
    shop: Shop, minute: float, *, settle_minutes: float = 0
) -> tuple[PurchaseCheck, ...]:
    """Every purchase of this shop. The workers of a test are done, so nothing is waited for."""
    async with read_only(shop.sessions) as connection:
        page = await check_page(
            connection,
            account_id=shop.account_id,
            checked_at=at(minute),
            size=1000,
            time_to_settle=timedelta(minutes=settle_minutes),
        )
    return page.checks


def findings(checks: Iterable[PurchaseCheck], verdict: Verdict | None = None) -> list[Finding]:
    return [item for check in checks for item in check.findings if verdict in (None, item.verdict)]


def codes(checks: Iterable[PurchaseCheck], verdict: Verdict | None = None) -> set[str]:
    return {str(item.code) for item in findings(checks, verdict)}


async def no_difference(shop: Shop, minute: float) -> tuple[PurchaseCheck, ...]:
    checks = await money_of(shop, minute)
    assert checks
    assert findings(checks, Verdict.DIFFERENCE) == []
    return checks
