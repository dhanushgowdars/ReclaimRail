"""Look for money that does not follow from the raw events, and tell a person. It stops nobody.

Runs beside the check of impossible states (``recovery_invariant_monitor``), which alone may pause
recovery. A difference here can be a fault, but also a ledger that has not caught up yet or an old
one that is already known (``DEC-257``). So it is written to the log and counted, a person can read
the evidence (docs/contracts.md, section 46), and nothing is paused or corrected.
"""

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.reconciliation import PageOfPurchases, PurchaseCheck, Verdict, check_page, read_only

LOGGER = logging.getLogger("reclaimrail.money-monitor")

# So many purchases are calculated again with each look. The next look takes the next ones.
PURCHASES_AT_ONCE: Final = 200


@dataclass(slots=True)
class MoneyRound:
    """Where the second calculation stands. A round goes through every purchase once."""

    after: UUID | None = None
    counted: Counter[Verdict] = field(default_factory=Counter)
    # The numbers of the last whole round.
    last: Counter[Verdict] | None = None

    def add(self, page: PageOfPurchases) -> None:
        self.counted.update(check.verdict for check in page.checks)
        self.after = page.next_after
        if self.after is None:
            self.last, self.counted = self.counted, Counter()

    def metrics(self) -> dict[str, int]:
        """The last whole round, or the first one so far."""
        shown = self.counted if self.last is None else self.last
        return {
            "money_matches": shown[Verdict.MATCHES],
            "money_differences": shown[Verdict.DIFFERENCE],
            "money_cannot_be_checked": shown[Verdict.CANNOT_BE_CHECKED],
        }


async def report_money_differences(
    session_factory: async_sessionmaker[AsyncSession], *, checked_at: datetime, money: MoneyRound
) -> tuple[PurchaseCheck, ...]:
    """Calculate the next purchases again and report each one with a difference. This only reads."""
    async with read_only(session_factory) as connection:
        page = await check_page(
            connection, checked_at=checked_at, after=money.after, size=PURCHASES_AT_ONCE
        )
    money.add(page)
    different = tuple(check for check in page.checks if check.verdict is Verdict.DIFFERENCE)
    for check in different:
        for item in check.differences:
            LOGGER.error(
                "Money difference for a person to look at, nothing was paused or changed: %s, %s. "
                "Purchase %s of shop %s. From the events: %s. Stored: %s. Events: %s",
                item.code.value,
                item.about,
                check.purchase_id,
                check.account_id or "unknown",
                item.calculated,
                item.stored,
                ", ".join(item.events) or "none",
            )
    return different
